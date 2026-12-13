// ELXN: electricity — Brazilian PLD and system, spark spreads, US hubs, hourly day-ahead prices by grid operator,
// volatility, power flows, ICE markets, outages and generation cost.
// Worker powermarket.py: GET /api/elxn/br|spark|us|iso|vol|outages|lcoe|lcoecalc; powerflows.py (flows, availability).
//   ELXN [BRASIL|SPARK|EUA|ISO|VOL|FLOWS|ICE|PARADAS|LCOE]    SPRK    UOUT    LCOE    ISO    VOLT    FLSW    ICE
import { qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, sparkline, table } from "../ui";
import { availSection, flowsTab, iceTab, isoTab, lcoeCalc, volTab } from "./elxntabs";
import {
  align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab,
} from "./energykit";

interface Pld { id: string; name_pt: string; name_en: string; date: string; last: number; month: string; mtd: number | null; prev_month: number | null; points: [string, number][] }
interface System { id: string; name_pt: string; name_en: string; mix_date: string | null; hydro: number | null; thermal: number | null; wind: number | null;
  solar: number | null; load: number | null; ear: number | null; ear_date: string | null; ear_year_ago: number | null; cmo: number | null }
interface Plant { code: string; name: string; sub: string; cvu: number | null; pld: number | null; spark: number | null; spark_month: number | null; days_above: number | null }
interface Hub { id: string; name_pt: string; name_en: string; date: string; last: number; avg30: number | null; points: [string, number][];
  d_pct?: number | null; w_pct?: number | null; m_pct?: number | null; y_pct?: number | null; high?: number | null; low?: number | null; mwh?: number | null }
interface Spark { br: { rows: Plant[]; cvu_start: string | null; cvu_end: string | null }; us: Hub[];
  eu: { date: string; last: number; avg30: number | null; points: [string, number][]; efficiency: number; ef: number } | null; heat_rate: number }
interface Unit { unit: string; power: number; since: string | null }
interface Cut { id: string; at: string; subsystems: string[]; states: string[]; mw: number; mwh: number; minutes: number }
interface Outages {
  nuclear: { date: string; units: number; offline: number; mean_power: number | null; below: Unit[]; history: [string, number, number][] } | null;
  br: { events: Cut[]; total: number; months: [string, number, number][] } | null;
}
interface Lcoe {
  world: { series: { name: string; points: [number, number][]; last: number; year: number; change_pct: number | null; from: number }[] } | null;
  aeo: { report: string; entry_year: number; dollars: number; url: string; rows: { name_pt: string; name_en: string; value: number }[] };
}

const TABS: Tab[] = [
  { id: "br", tails: ["BRASIL", "BR", "BRAZIL", "PLD"], pt: "Brasil", en: "Brazil" },
  { id: "spark", tails: ["SPARK"], pt: "Spark spread", en: "Spark spread" },
  { id: "us", tails: ["HUBS", "EUA", "US"], pt: "EUA (hubs)", en: "US (hubs)" },
  { id: "iso", tails: ["ISO", "HORARIO", "HOURLY"], pt: "Preço horário", en: "Hourly prices" },
  { id: "vol", tails: ["VOL", "VOLATILIDADE", "VOLATILITY"], pt: "Volatilidade", en: "Volatility" },
  { id: "flows", tails: ["FLOWS", "FLUXOS"], pt: "Fluxos", en: "Flows" },
  { id: "ice", tails: ["ICE"], pt: "ICE", en: "ICE" },
  { id: "outages", tails: ["PARADAS", "OUTAGES"], pt: "Paradas", en: "Outages" },
  { id: "lcoe", tails: ["LCOE"], pt: "Custo de geração", en: "Generation cost" },
];
const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
const gw = (x: number | null) => (x == null ? "—" : n(x / 1000, 1));
const money = (x: number | null) => el("span", { class: "nrg-calc" }, signed(x, 2));

async function brTab(v: View) {
  await page<{ prices: Pld[]; system: System[] } & Prov>(v, "CCEE · ONS", "/api/elxn/br?months=3", (d) => {
    const a = align(d.prices.map((p) => p.points));
    wrap(v,
      stats(...d.prices.map((p) => stat(`PLD ${p.id} · ${p.date}`, `R$ ${n(p.last, 2)}`, `${t("mês", "month")} ${n(p.mtd, 2)} · ${t("anterior", "previous")} ${n(p.prev_month, 2)}`, name(p)))),
      section(t("PLD médio diário (R$/MWh)", "Daily average PLD (R$/MWh)"),
        chart({ labels: a.labels, lines: d.prices.map((p, i) => ({ name: p.id, color: COLORS[i], values: a.values[i] })) })),
      section(t("Sistema (média de 7 dias, GW médios)", "System (7-day average, average GW)"),
        scroll(table<System>(d.system, [
          { key: "name", label: t("Submercado", "Submarket"), fmt: (_, r) => name(r), raw: (r) => name(r) },
          { key: "load", label: t("Carga", "Load"), num: true, fmt: gw },
          { key: "hydro", label: t("Hídrica", "Hydro"), num: true, fmt: gw },
          { key: "thermal", label: t("Térmica", "Thermal"), num: true, fmt: gw },
          { key: "wind", label: t("Eólica", "Wind"), num: true, fmt: gw },
          { key: "solar", label: "Solar", num: true, fmt: gw },
          { key: "ear", label: t("Reservatórios %", "Reservoirs %"), num: true, fmt: (x) => n(x, 1) },
          { key: "ear_year_ago", label: t("há 1 ano %", "1 year ago %"), num: true, fmt: (x) => n(x, 1) },
          { key: "cmo", label: "CMO R$/MWh", num: true, fmt: (x) => n(x, 2) },
          { key: "mix_date", label: t("Até", "Through") },
        ]))),
      notes(d, t("PLD é definido para o dia seguinte, por isso a última data pode ser amanhã. Curtailment de eólica e solar: BNEF", "PLD is set a day ahead, so the last date can be tomorrow. Wind and solar curtailment: BNEF")));
    status(v, d, 24 * 60, t("PLD horário (CCEE) e operação do ONS", "hourly PLD (CCEE) and ONS operation"));
    v.setExport(() => ({ name: "pld_diario", header: ["date", ...d.prices.map((p) => p.id)], rows: a.labels.map((day, i) => [day, ...a.values.map((s) => s[i])]) }));
  });
}

async function sparkTab(v: View) {
  const hr = v.ctx.tails.find((x) => /^HR\d+([.,]\d+)?$/i.test(x))?.slice(2).replace(",", ".");
  await page<Spark & Prov>(v, "CCEE · ONS · EIA", `/api/elxn/spark?${qs({ hr })}`, (d) => {
    const field = el("input", { class: "field sm", type: "number", step: "0.1", min: "5", max: "15", value: String(d.heat_rate),
      "aria-label": t("Heat rate (MMBtu/MWh)", "Heat rate (MMBtu/MWh)") }) as HTMLInputElement;
    field.addEventListener("change", () => v.retail(["SPARK", `HR${field.value}`]));
    const us = align(d.us.map((h) => h.points));
    wrap(v,
      section(`${t("Brasil: PLD − CVU das térmicas a gás (R$/MWh)", "Brazil: PLD − CVU of gas plants (R$/MWh)")} — ${t("CVU da semana", "CVU week")} ${d.br.cvu_start ?? "—"}`,
        scroll(table<Plant>(d.br.rows, [
          { key: "name", label: t("Usina", "Plant") }, { key: "sub", label: t("Submercado", "Submarket") },
          { key: "cvu", label: "CVU", num: true, fmt: (x) => n(x, 2) },
          { key: "pld", label: "PLD", num: true, fmt: (x) => n(x, 2) },
          { key: "spark", label: "PLD − CVU", num: true, fmt: money },
          { key: "spark_month", label: t("média do mês − CVU", "month average − CVU"), num: true, fmt: money },
          { key: "days_above", label: t("dias PLD > CVU (30d)", "days PLD > CVU (30d)"), num: true, fmt: (x) => (x == null ? "—" : `${n(x, 0)}%`) },
        ]), "tall")),
      section(t("EUA: preço de ponta − heat rate × Henry Hub (US$/MWh)", "US: peak price − heat rate × Henry Hub (US$/MWh)"),
        el("div", { class: "nrg-conv" }, el("label", {}, t("Heat rate (MMBtu/MWh)", "Heat rate (MMBtu/MWh)"), field)),
        scroll(table<Hub>(d.us, [
          { key: "name", label: "Hub", fmt: (_, r) => name(r), raw: (r) => name(r) },
          { key: "last", label: "Spark", num: true, fmt: money },
          { key: "avg30", label: t("média 30 pregões", "30-session average"), num: true, fmt: money },
          { key: "date", label: t("Entrega", "Delivery") },
        ])),
        chart({ labels: us.labels, lines: d.us.slice(0, 4).map((h, i) => ({ name: name(h), color: COLORS[i], values: us.values[i] })) })),
      d.eu ? section(t("Alemanha: clean spark spread (EUR/MWh)", "Germany: clean spark spread (EUR/MWh)"),
        stats(stat(`${d.eu.date}`, money(d.eu.last)), stat(t("Média 30 dias", "30-day average"), money(d.eu.avg30))),
        chart({ labels: d.eu.points.map((p) => p[0]), lines: [{ name: t("clean spark", "clean spark"), color: COLORS[0], values: d.eu.points.map((p) => p[1]) }] })) : null,
      notes(d, t("Margens brutas e calculadas. CVU já inclui combustível e O&M variável. EUA sem carbono. Alemanha: eficiência 50%, 0,202 tCO2/MWh de gás, TTF futuro e leilão EUA do dia",
        "Gross, computed margins. CVU already holds fuel and variable O&M. US without carbon. Germany: 50% efficiency, 0.202 tCO2 per MWh of gas, TTF future and the day's EUA auction")));
    status(v, d, 24 * 60, t("spark spreads calculados", "computed spark spreads"));
    v.setExport(() => ({ name: "spark_br", header: ["plant", "submarket", "cvu", "pld", "spark", "spark_month", "days_above_pct"],
      rows: d.br.rows.map((r) => [r.name, r.sub, r.cvu, r.pld, r.spark, r.spark_month, r.days_above]) }));
  });
}

async function usTab(v: View) {
  await page<{ rows: Hub[] } & Prov>(v, "EIA · ICE", "/api/elxn/us", (d) => {
    const a = align(d.rows.map((h) => h.points));
    wrap(v,
      scroll(table<Hub>(d.rows, [
        { key: "name", label: "Hub", fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: "US$/MWh", num: true, fmt: (x) => n(x, 2) },
        { key: "d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 1) },
        { key: "w_pct", label: "1S %", num: true, fmt: (x) => signed(x, 1) },
        { key: "m_pct", label: "1M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "avg30", label: t("média 30", "30 average"), num: true, fmt: (x) => n(x, 2) },
        { key: "low", label: t("Mín.", "Low"), num: true, fmt: (x) => n(x, 2) },
        { key: "high", label: t("Máx.", "High"), num: true, fmt: (x) => n(x, 2) },
        { key: "mwh", label: "MWh", num: true, fmt: (x) => n(x, 0) },
        { key: "points", label: t("Tendência", "Trend"), fmt: (_, r) => sparkline(r.points.slice(-60).map((p) => p[1]), 90, 18), raw: () => null },
        { key: "date", label: t("Entrega", "Delivery") },
      ])),
      chart({ labels: a.labels, lines: d.rows.map((h, i) => ({ name: name(h), color: COLORS[i % COLORS.length], values: a.values[i] })), height: 260 }),
      notes(d, t("Preço médio ponderado dos negócios de ponta na ICE, publicado pela EIA a cada duas semanas; não é o preço horário dos operadores (ISOs)",
        "Volume-weighted average of ICE peak trades, published by the EIA every two weeks; not the hourly price of the grid operators (ISOs)")));
    status(v, d, 14 * 24 * 60, t("hubs atacadistas ICE via EIA", "ICE wholesale hubs via EIA"));
    v.setExport(() => ({ name: "elxn_eua", header: ["date", ...d.rows.map((h) => h.id)], rows: a.labels.map((day, i) => [day, ...a.values.map((s) => s[i])]) }));
  });
}

async function outagesTab(v: View) {
  await page<Outages & Prov>(v, "NRC · ONS", "/api/elxn/outages", (d) => {
    const nuc = d.nuclear, br = d.br;
    const avail = el("div", {});
    wrap(v,
      nuc ? section(`${t("Reatores nucleares dos EUA", "US nuclear reactors")} — ${nuc.date}`,
        stats(stat(t("Unidades", "Units"), String(nuc.units)), stat(t("Desligadas", "Offline"), String(nuc.offline)),
          stat(t("Potência média", "Mean power"), `${n(nuc.mean_power, 1)}%`)),
        chart({ labels: nuc.history.map((h) => h[0]), digits: 1, lines: [{ name: t("potência média %", "mean power %"), color: COLORS[0], values: nuc.history.map((h) => h[2]) }] }),
        scroll(table<Unit>(nuc.below, [
          { key: "unit", label: t("Abaixo de 100%", "Below 100%") },
          { key: "power", label: t("Potência %", "Power %"), num: true, fmt: (x) => n(x, 0) },
          { key: "since", label: t("Desde", "Since"), fmt: (x) => x ?? "—" },
        ]), "tall")) : null,
      br ? section(`${t("Brasil: interrupções de carga (ONS)", "Brazil: load interruptions (ONS)")} — ${br.total} ${t("ocorrências em 400 dias", "events in 400 days")}`,
        chart({ labels: br.months.map((m) => m[0]), digits: 0, lines: [{ name: t("energia não suprida (MWh)", "energy not supplied (MWh)"), color: COLORS[1], values: br.months.map((m) => m[2]) }] }),
        scroll(table<Cut>(br.events, [
          { key: "at", label: t("Quando", "When") },
          { key: "states", label: "UF", fmt: (x: string[]) => x.join(", "), raw: (r) => r.states.join(" ") },
          { key: "mw", label: t("Carga cortada MW", "Load cut MW"), num: true, fmt: (x) => n(x, 0) },
          { key: "mwh", label: "MWh", num: true, fmt: (x) => n(x, 0) },
          { key: "minutes", label: t("Minutos", "Minutes"), num: true, fmt: (x) => n(x, 0) },
          { key: "id", label: t("Perturbação", "Disturbance") },
        ]), "tall")) : null,
      avail,
      notes(d, t("Sem calendário gratuito de paradas programadas unidade a unidade", "No free unit-by-unit schedule of planned outages")));
    void availSection(v, avail);
    status(v, d, 24 * 60, t("status de reatores (NRC) e interrupções (ONS)", "reactor status (NRC) and interruptions (ONS)"));
    if (br) v.setExport(() => ({ name: "interrupcoes_ons", header: ["at", "states", "mw", "mwh", "minutes", "id"],
      rows: br.events.map((e) => [e.at, e.states.join(" "), e.mw, e.mwh, e.minutes, e.id]) }));
  });
}

async function lcoeTab(v: View) {
  await page<Lcoe & Prov>(v, "IRENA · EIA", "/api/elxn/lcoe", (d) => {
    const series = d.world?.series ?? [];
    const a = align(series.map((s) => s.points.map((p) => [String(p[0]), p[1]] as [string, number])));
    const calculator = el("div", {});
    wrap(v,
      calculator,
      series.length ? section(t("Custo nivelado mundial de projetos novos (IRENA, US$/MWh)", "World levelised cost of new projects (IRENA, US$/MWh)"),
        chart({ labels: a.labels, digits: 0, height: 260, lines: series.map((s, i) => ({ name: s.name, color: COLORS[i % COLORS.length], values: a.values[i] })) }),
        scroll(table(series, [
          { key: "name", label: t("Tecnologia", "Technology") },
          { key: "last", label: "US$/MWh", num: true, fmt: (x) => n(x, 0) },
          { key: "year", label: t("Ano", "Year") },
          { key: "change_pct", label: t("Variação %", "Change %"), num: true, fmt: (x) => signed(x, 0) },
          { key: "from", label: t("desde", "since") },
        ]))) : null,
      section(`${d.aeo.report}: ${t("usinas entrando em", "plants entering service in")} ${d.aeo.entry_year} (US$ ${d.aeo.dollars}/MWh, ${t("média dos EUA", "US average")})`,
        stats(...d.aeo.rows.map((r) => stat(name(r), `US$ ${n(r.value, 0)}`))),
        el("div", { class: "nrg-note" }, t("Valores citados no texto do relatório (créditos fiscais e custos por componente: ver o relatório). ", "Values stated in the report's text (tax credits and cost components: see the report). "),
          el("a", { href: d.aeo.url, target: "_blank", rel: "noreferrer noopener" }, d.aeo.url))),
      notes(d, t("Fluxo de caixa de um projeto próprio (preço, dívida, TIR): CASH (BNEF)", "Cash flow of your own project (price, debt, IRR): CASH (BNEF)")));
    void lcoeCalc(v, calculator);
    status(v, d, 31 * 24 * 60, t("séries anuais", "annual series"));
    v.setExport(() => ({ name: "lcoe", header: ["year", ...series.map((s) => s.name)], rows: a.labels.map((y, i) => [y, ...a.values.map((s) => s[i])]) }));
  });
}

const SCREENS: Record<string, (v: View) => Promise<void>> = { br: brTab, spark: sparkTab, us: usTab, iso: isoTab, vol: volTab, flows: flowsTab, ice: iceTab, outages: outagesTab, lcoe: lcoeTab };

/** Words that are choices inside a tab, not tab names: "ISO BR" is the hourly tab's Brazil, not the Brazil tab. */
const CHOICES: Record<string, string[]> = { iso: ["CAISO", "MISO", "ISONE", "NYISO", "PJM", "EU", "BR"], flows: ["BR", "US", "EU"] };

async function screen(v: View, start: string) {
  const first = v.ctx.tails[0]?.toUpperCase() ?? "";
  const tab = CHOICES[start]?.includes(first) ? start
    : tabFromTails(TABS, first === "ISO" || first === "FLOWS" ? [first] : v.ctx.tails, start);
  tabBar(v, TABS, tab);
  await SCREENS[tab](v);
}

register({
  name: "ELXN",
  title: ["Eletricidade: preços e sistema", "Electricity: prices and system"],
  tails: ["BRASIL", "BR", "PLD", "SPARK", "EUA", "US", "HUBS", "ISO", "VOL", "FLOWS", "ICE", "PARADAS", "OUTAGES", "LCOE"],
  usage: "ELXN [BRASIL | SPARK | EUA | ISO | VOL | FLOWS | ICE | PARADAS | LCOE]",
  examples: ["ELXN", "ELXN ISO", "ELXN SPARK"],
  help: [
    "Mercado de eletricidade: PLD por submercado e a operação do ONS; spark spreads; hubs dos EUA; preço horário do dia seguinte por operador (CAISO, MISO, ISO-NE, NYISO, PJM, Europa, Brasil); volatilidade; fluxos entre regiões; mercados da ICE; paradas e capacidade indisponível; custo nivelado de geração com calculadora. Spreads e médias são calculados aqui.",
    "Electricity market: PLD by submarket and ONS operation; spark spreads; US hubs; hourly day-ahead prices by grid operator (CAISO, MISO, ISO-NE, NYISO, PJM, Europe, Brazil); volatility; flows between regions; ICE markets; outages and unavailable capacity; levelised cost of generation with a calculator. Spreads and averages are computed here.",
  ],
  render: (v) => screen(v, "br"),
});

register({
  name: "SPRK",
  title: ["Spark spread", "Spark spread"],
  usage: "SPRK",
  examples: ["SPRK"],
  help: [
    "Margem bruta de usinas a gás: PLD − CVU de cada térmica no Brasil, preço de ponta menos heat rate × Henry Hub nos hubs dos EUA e clean spark spread na Alemanha. Calculado aqui. Abre a aba de spark spread do ELXN.",
    "Gross margin of gas-fired plants: PLD − CVU of each Brazilian plant, peak price less heat rate × Henry Hub at US hubs and the German clean spark spread. Computed here. Opens the spark spread tab of ELXN.",
  ],
  render: (v) => screen(v, "spark"),
});

register({
  name: "UOUT",
  title: ["Paradas de usinas e interrupções", "Plant outages and interruptions"],
  usage: "UOUT",
  examples: ["UOUT"],
  help: [
    "Reatores nucleares dos EUA abaixo da potência total (NRC) e interrupções de carga no Brasil (ONS). Abre a aba de paradas do ELXN.",
    "US nuclear reactors below full power (NRC) and Brazilian load interruptions (ONS). Opens the outages tab of ELXN.",
  ],
  render: (v) => screen(v, "outages"),
});

register({
  name: "LCOE",
  title: ["Custo nivelado de geração", "Levelised cost of electricity"],
  usage: "LCOE",
  examples: ["LCOE"],
  help: [
    "Custo nivelado de energia por tecnologia: série mundial da IRENA (via Our World in Data) e os valores da EIA AEO2025 para usinas novas nos EUA. Abre a aba de custo do ELXN.",
    "Levelised cost of electricity by technology: IRENA's world series (via Our World in Data) and the EIA AEO2025 values for new US plants. Opens the cost tab of ELXN.",
  ],
  render: (v) => screen(v, "lcoe"),
});

register({
  name: "ISO",
  title: ["Preço horário por operador do sistema", "Hourly prices by grid operator"],
  tails: ["CAISO", "MISO", "ISONE", "NYISO", "PJM", "EU", "BR"],
  usage: "ISO [CAISO | MISO | ISONE | NYISO | PJM | EU | BR] [AAAA-MM-DD]",
  examples: ["ISO", "ISO CAISO", "ISO BR"],
  help: [
    "Preço do dia seguinte hora a hora nos hubs de cada operador (CAISO, MISO, ISO-NE, NYISO, PJM com chave), na Europa e no Brasil (PLD), com média, ponta, fora de ponta e extremos. Abre a aba de preço horário do ELXN.",
    "Day-ahead price hour by hour at each operator's hubs (CAISO, MISO, ISO-NE, NYISO, PJM with a key), in Europe and Brazil (PLD), with average, on-peak, off-peak and extremes. Opens the hourly tab of ELXN.",
  ],
  render: (v) => screen(v, "iso"),
});

register({
  name: "VOLT",
  title: ["Volatilidade de energia", "Energy volatility"],
  usage: "VOLT",
  examples: ["VOLT"],
  help: [
    "Volatilidade anualizada em 30, 90 e 250 observações dos preços de eletricidade (hubs dos EUA, PLD, Alemanha) e combustíveis (petróleo, gás), com percentil e maior variação. Calculado aqui. Para o papel: VOLT US.",
    "Annualised volatility over 30, 90 and 250 observations of power prices (US hubs, PLD, Germany) and fuels (oil, gas), with percentile and largest move. Computed here. For the listed security: VOLT US.",
  ],
  render: (v) => screen(v, "vol"),
});

register({
  name: "FLSW",
  title: ["Fluxos de energia elétrica", "Electricity flows"],
  tails: ["BR", "US", "EU"],
  usage: "FLSW [BR | US | EU [país]]",
  examples: ["FLSW", "FLSW US", "FLSW EU FR"],
  help: [
    "Intercâmbio entre os subsistemas brasileiros (ONS), demanda, geração e exportação líquida das áreas de controle dos EUA (EIA-930) e fluxos físicos entre países europeus (ENTSO-E via energy-charts). Abre a aba de fluxos do ELXN.",
    "Interchange between Brazilian subsystems (ONS), demand, generation and net export of US balancing authorities (EIA-930) and physical flows between European countries (ENTSO-E via energy-charts). Opens the flows tab of ELXN.",
  ],
  render: (v) => screen(v, "flows"),
});

register({
  name: "ICE",
  title: ["Mercados da ICE", "ICE markets"],
  usage: "ICE",
  examples: ["ICE", "ICE US"],
  help: [
    "Futuros negociados na ICE (Brent, gasóleo, gás TTF, permissões de carbono, softs) com atraso e os hubs elétricos da ICE publicados pela EIA. Para a ação da Intercontinental Exchange: ICE US.",
    "Futures traded at ICE (Brent, gasoil, TTF gas, carbon allowances, softs), delayed, and the ICE power hubs the EIA publishes. For Intercontinental Exchange's stock: ICE US.",
  ],
  render: (v) => screen(v, "ice"),
});
