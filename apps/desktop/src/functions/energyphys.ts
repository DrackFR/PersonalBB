// The physical-price tabs of NRGP: crude grades (CRUD/OIL), gas hubs (NATG/EGAS), everything per MMBtu (BTU), coal
// (COAL), relative value with positioning (RVP) and the arbitrage calculator (CARC). Worker energyprices.py:
// GET /api/nrgp/grades|hubs|btu|coal|relval. Registers no function (nrgp.ts does).
import { api } from "../api";
import { t } from "../format";
import { load, save } from "../state";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import { arbMargin, COSTS, lngNetback, type Costs } from "./energycalc";
import { align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov } from "./energykit";

type Point = [string, number];
interface Change { last: number | null; date: string | null; d: number | null; d_pct: number | null; w_pct: number | null; m_pct: number | null;
  ytd_pct: number | null; y_pct: number | null }
interface Grade { id: string; name_pt: string; name_en: string; freq: "D" | "M"; date: string; last: number; brent: number | null; diff: number | null;
  chg: number | null; api_gravity: number | null; sulphur: number | null; source: string; points: Point[] }
interface Region { id: string; region: string; gas_point: string; power_point: string; gas: number | null; gas_d_pct: number | null;
  power: number | null; power_d_pct: number | null; spark: number | null; basis: number | null; points: Point[] }
interface World extends Change { id: string; name_pt: string; name_en: string; points: Point[] }
interface Btu { id: string; group: string; name_pt: string; name_en: string; price: number; unit: string; heat: number; usd_mmbtu: number;
  date: string; freq: string; source: string }
interface Basin { id: string; name_pt: string; name_en: string; unit: string; date: string; last: number; prev: number | null;
  usd_mmbtu: number | null; points: Point[] }
interface Monthly { id: string; name_pt: string; name_en: string; unit: string; date: string; last: number; points: Point[] }
interface Rel { id: string; name_pt: string; name_en: string; unit: string; date: string; last: number; avg_1y: number | null; z_1y: number | null;
  z_5y: number | null; pctile_5y: number | null; points: Point[] }
interface Cot { code: string; name: string; date: string; net_pct: number; pctile: number | null; change_4w: number | null; points: Point[] }

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
const calc = (x: number | null | undefined, digits = 2) => el("span", { class: "nrg-calc" }, n(x, digits));
const spark = (points: Point[], last = 120) => sparkline(points.slice(-last).map((p) => p[1]), 90, 18);
const linesOf = (rows: { label: string; points: Point[] }[], digits = 2, height?: number) => {
  const a = align(rows.map((r) => r.points));
  return chart({ labels: a.labels, digits, height, lines: rows.map((r, i) => ({ name: r.label, color: COLORS[i % COLORS.length], values: a.values[i] })) });
};

// ------------------------------------------------------------------ crude grades

export async function gradesTab(v: View) {
  await page<{ rows: Grade[] } & Prov>(v, "EIA · Alberta · World Bank", "/api/nrgp/grades", (d) => {
    const of = (freq: "D" | "M") => d.rows.filter((r) => r.freq === freq).map((r) => ({ label: `${name(r)} (US$/bbl)`, points: r.points }));
    wrap(v,
      scroll(table<Grade>(d.rows, [
        { key: "name", label: t("Tipo de petróleo", "Crude grade"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: "US$/bbl", num: true, fmt: (x) => n(x, 2) },
        { key: "chg", label: t("Δ anterior", "Δ prior"), num: true, fmt: (x) => signed(x, 2) },
        { key: "diff", label: t("vs Brent", "vs Brent"), num: true, headTitle: t("Diferença para o Brent na mesma data (calculada aqui)", "Difference to Brent on the same date (computed here)"),
          fmt: (x) => el("span", { class: "nrg-calc" }, signed(x, 2)) },
        { key: "freq", label: t("Frequência", "Frequency"), fmt: (x) => (x === "D" ? t("diária", "daily") : t("média mensal", "monthly average")) },
        { key: "date", label: t("Data", "Date") },
        { key: "api_gravity", label: "°API", num: true, fmt: (x) => n(x, 1) },
        { key: "sulphur", label: t("Enxofre %", "Sulphur %"), num: true, fmt: (x) => n(x, 2) },
        { key: "source", label: t("Fonte", "Source") },
        { key: "points", label: t("Histórico", "History"), fmt: (_, r) => spark(r.points), raw: () => null },
      ])),
      el("div", { class: "nrg-two" }, linesOf(of("D")), linesOf(of("M"))),
      notes(d, t("°API e enxofre são valores típicos de ensaio, aproximados. Urais, Bonny Light e as demais misturas cotadas por agências (Platts, Argus) são pagas",
        "°API and sulphur are typical assay values, approximate. Urals, Bonny Light and the other agency-quoted blends (Platts, Argus) are paid data")));
    status(v, d, 24 * 60, t("tipos de petróleo", "crude grades"));
    v.setExport(() => ({ name: "crud", header: ["id", "name", "freq", "date", "usd_bbl", "diff_brent", "api_gravity", "sulphur", "source"],
      rows: d.rows.map((r) => [r.id, name(r), r.freq, r.date, r.last, r.diff, r.api_gravity, r.sulphur, r.source]) }));
  });
}

// ------------------------------------------------------------------ gas hubs

export async function hubsTab(v: View) {
  await page<{ regions: Region[]; world: World[]; close: string | null } & Prov>(v, "EIA · National Gas · Yahoo", "/api/nrgp/hubs", (d) => {
    const host = el("div", {});
    const show = (r: Region) => fill(host, section(`${r.region} — ${r.gas_point} (US$/MMBtu)`, linesOf([{ label: r.gas_point, points: r.points }])));
    wrap(v,
      section(t("Europa, Ásia e EUA (US$/MMBtu)", "Europe, Asia and US (US$/MMBtu)"),
        scroll(table<World>(d.world, [
          { key: "name", label: t("Praça", "Hub"), fmt: (_, r) => name(r), raw: (r) => name(r) },
          { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => (r.id === "NBP_SPOT" || r.id === "TTF" ? calc(x) : n(x, 2)) },
          { key: "d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 1) },
          { key: "w_pct", label: "1S %", num: true, fmt: (x) => signed(x, 1) },
          { key: "m_pct", label: "1M %", num: true, fmt: (x) => signed(x, 1) },
          { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
          { key: "date", label: t("Data", "Date") },
          { key: "points", label: t("Histórico", "History"), fmt: (_, r) => spark(r.points, 250), raw: () => null },
        ])),
        linesOf(d.world.map((w) => ({ label: name(w), points: w.points })))),
      d.regions.length ? section(`${t("EUA: gás físico e eletricidade por região, entrega no dia seguinte", "US: physical gas and power by region, next-day delivery")} · ${d.close ?? "—"}`,
        scroll(table<Region>(d.regions, [
          { key: "region", label: t("Região", "Region") },
          { key: "gas_point", label: t("Ponto de gás", "Gas point") },
          { key: "gas", label: "US$/MMBtu", num: true, fmt: (x) => n(x, 2) },
          { key: "gas_d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 1) },
          { key: "basis", label: t("Base vs Henry", "Basis vs Henry"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, signed(x, 2)) },
          { key: "power", label: t("Energia US$/MWh", "Power US$/MWh"), num: true, fmt: (x) => n(x, 2) },
          { key: "power_d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 1) },
          { key: "spark", label: t("Spark spread", "Spark spread"), num: true, fmt: (x) => n(x, 2) },
        ], { onRow: show })),
        el("div", { class: "nrg-note" }, t("Clique numa região para o histórico acumulado neste computador.", "Click a region for the history collected on this computer.")),
        host) : null,
      notes(d, t("TTF e JKM são futuros do primeiro mês, não preço físico. O preço britânico é o SAP publicado pela National Gas, convertido aqui",
        "TTF and JKM are front-month futures, not physical prices. The British price is the SAP published by National Gas, converted here"),
        t("Estocagem europeia: GFLOW EU · balanço dos EUA: NRGZ", "European storage: GFLOW EU · US balance: NRGZ")));
    status(v, d, 24 * 60, t("preços de gás físicos e futuros", "physical and futures gas prices"));
    v.setExport(() => ({ name: "natg", header: ["hub", "date", "usd_mmbtu"],
      rows: [...d.world.map((w) => [name(w), w.date, w.last]), ...d.regions.map((r) => [r.gas_point, d.close, r.gas])] }));
  });
}

// ------------------------------------------------------------------ everything per MMBtu

const BTU_GROUPS: Record<string, [string, string]> = { oil: ["Petróleo", "Crude"], product: ["Derivados", "Products"], ngl: ["LGN", "NGL"],
  gas: ["Gás", "Gas"], coal: ["Carvão", "Coal"], power: ["Eletricidade", "Power"], brazil: ["Brasil (bomba)", "Brazil (pump)"] };

export async function btuTab(v: View) {
  await page<{ rows: Btu[] } & Prov>(v, "EIA · ICE · ANP", "/api/nrgp/btu", (d) => {
    const top = Math.max(...d.rows.map((r) => r.usd_mmbtu), 1);
    wrap(v,
      el("div", { class: "nrg-note" }, t("Quanto custa um milhão de Btu em cada combustível: preço ÷ conteúdo de calor (PCS aproximado). Conversor de unidades: ",
        "What a million Btu costs in each fuel: price ÷ heat content (approximate HHV). Unit converter: "),
        el("button", { type: "button", class: "chip", onclick: () => v.run("UNTC") }, "UNTC")),
      scroll(table<Btu>(d.rows, [
        { key: "name", label: t("Combustível", "Fuel"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "group", label: t("Grupo", "Group"), fmt: (x: string) => t(...(BTU_GROUPS[x] ?? [x, x])) },
        { key: "usd_mmbtu", label: "US$/MMBtu", num: true, fmt: (x) => calc(x) },
        { key: "bar", label: "", fmt: (_, r) => el("i", { class: "nrg-barmark", style: { width: `${Math.max(1, (r.usd_mmbtu / top) * 100)}%` } }), raw: () => null, width: "140px" },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x) => n(x, 2) },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "heat", label: t("MMBtu por unidade", "MMBtu per unit"), num: true, fmt: (x) => n(x, 4) },
        { key: "date", label: t("Data", "Date") },
        { key: "source", label: t("Fonte", "Source") },
      ])),
      notes(d, t("Calor: EIA Monthly Energy Review, anexo A; gasolina brasileira com 30% de etanol; carvão térmico de 6.000 kcal/kg",
        "Heat: EIA Monthly Energy Review, appendix A; Brazilian gasoline with 30 % ethanol; 6,000 kcal/kg thermal coal")));
    status(v, d, 24 * 60, t("preços por conteúdo de energia", "prices per energy content"));
    v.setExport(() => ({ name: "btu", header: ["id", "name", "group", "price", "unit", "mmbtu_per_unit", "usd_mmbtu", "date", "source"],
      rows: d.rows.map((r) => [r.id, name(r), r.group, r.price, r.unit, r.heat, r.usd_mmbtu, r.date, r.source]) }));
  });
}

// ------------------------------------------------------------------ coal

export async function coalTab(v: View) {
  await page<{ basins: Basin[]; api2: (Change & { contract: string; unit: string; points: Point[] }) | null; monthly: Monthly[] } & Prov>(
    v, "EIA · ICE · World Bank", "/api/nrgp/coal", (d) => {
      const api2 = d.api2;
      wrap(v,
        stats(
          api2 ? stat(`API2 ${t("Roterdã", "Rotterdam")} · ${api2.contract}`, `${n(api2.last, 2)} US$/t`, signed(api2.y_pct, 1, "% 12M"), t("Futuro ICE do primeiro mês", "ICE front-month future")) : null,
          ...d.basins.map((b) => stat(`${name(b)} · ${b.date}`, `${n(b.last, 2)} US$/short t`, signed(b.prev == null ? null : b.last - b.prev, 2, t(" na semana", " w/w"))))),
        d.basins.length ? section(t("Carvão físico dos EUA por bacia (semanal, EIA)", "US physical coal by basin (weekly, EIA)"),
          scroll(table<Basin>(d.basins, [
            { key: "name", label: t("Bacia", "Basin"), fmt: (_, r) => name(r), raw: (r) => name(r) },
            { key: "last", label: "US$/short t", num: true, fmt: (x) => n(x, 2) },
            { key: "prev", label: t("Semana anterior", "Week before"), num: true, fmt: (x) => n(x, 2) },
            { key: "usd_mmbtu", label: "US$/MMBtu", num: true, fmt: (x) => n(x, 2) },
            { key: "date", label: t("Semana", "Week") },
            { key: "points", label: t("Histórico", "History"), fmt: (_, r) => spark(r.points, 104), raw: () => null },
          ])),
          linesOf(d.basins.map((b) => ({ label: name(b), points: b.points })))) : null,
        api2 ? section(t("API2 (Roterdã), ajuste diário do primeiro mês", "API2 (Rotterdam), daily front-month settlement"),
          linesOf([{ label: "API2 US$/t", points: api2.points }])) : null,
        d.monthly.length ? section(t("Referências mensais (Banco Mundial)", "Monthly benchmarks (World Bank)"),
          linesOf(d.monthly.map((m) => ({ label: `${name(m)} (${m.unit})`, points: m.points })))) : null,
        notes(d, t("Preços físicos diários de Newcastle e API2 (índices globalCOAL, Argus) são pagos", "Daily physical Newcastle and API2 indices (globalCOAL, Argus) are paid data")));
      status(v, d, 7 * 24 * 60, t("carvão semanal, futuro e mensal", "weekly, futures and monthly coal"));
      v.setExport(() => {
        const a = align(d.basins.map((b) => b.points));
        return { name: "coal", header: ["week", ...d.basins.map((b) => b.id)], rows: a.labels.map((w, i) => [w, ...a.values.map((s) => s[i])]) };
      });
    });
}

// ------------------------------------------------------------------ relative value

const zCell = (x: number | null) => (x == null ? "—" : el("span", { class: `nrg-calc ${x >= 2 ? "nrg-up" : x <= -2 ? "nrg-down" : ""}` }, n(x, 2)));

export async function relvalTab(v: View) {
  await page<{ rows: Rel[]; cot: Cot[] } & Prov>(v, "EIA · Yahoo · CFTC", "/api/nrgp/relval", (d) => {
    const host = el("div", {});
    const show = (label: string, points: Point[], digits = 2) => fill(host, section(label, linesOf([{ label, points }], digits)));
    wrap(v,
      section(t("Relações entre commodities: onde estão contra a própria história", "Commodity relationships: where they sit against their own history"),
        scroll(table<Rel>(d.rows, [
          { key: "name", label: t("Relação", "Relationship"), fmt: (_, r) => name(r), raw: (r) => name(r) },
          { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => calc(x) },
          { key: "unit", label: t("Unidade", "Unit") },
          { key: "avg_1y", label: t("Média 1a", "1y average"), num: true, fmt: (x) => calc(x) },
          { key: "z_1y", label: "Z 1a", num: true, fmt: (x) => zCell(x) },
          { key: "z_5y", label: "Z 5a", num: true, fmt: (x) => zCell(x) },
          { key: "pctile_5y", label: t("Percentil 5a", "5y percentile"), num: true, fmt: (x) => calc(x, 0) },
          { key: "date", label: t("Data", "Date") },
          { key: "points", label: t("5 anos", "5 years"), fmt: (_, r) => sparkline(r.points.map((p) => p[1]), 90, 18), raw: () => null },
        ], { onRow: (r) => show(`${name(r)} (${r.unit})`, r.points) }))),
      host,
      section(t("Posição líquida dos gestores de recursos (CFTC, % dos contratos em aberto)", "Managed-money net position (CFTC, % of open interest)"),
        scroll(table<Cot>(d.cot, [
          { key: "name", label: t("Mercado", "Market") },
          { key: "net_pct", label: t("Líquida %", "Net %"), num: true, fmt: (x) => signed(x, 1) },
          { key: "change_4w", label: t("Δ 4 semanas", "Δ 4 weeks"), num: true, fmt: (x) => signed(x, 1) },
          { key: "pctile", label: t("Percentil 3a", "3y percentile"), num: true, fmt: (x) => calc(x, 0) },
          { key: "date", label: t("Data", "Date") },
          { key: "points", label: t("3 anos", "3 years"), fmt: (_, r) => sparkline(r.points.map((p) => p[1]), 90, 18), raw: () => null },
        ], { onRow: (r) => show(`${r.name} — ${t("posição líquida %", "net position %")}`, r.points, 1) }))),
      notes(d, t("Z = (último − média) ÷ desvio-padrão da janela; percentil = fração da janela menor ou igual ao último. Clique numa linha para o gráfico. Curvas: CRVP",
        "Z = (last − mean) ÷ standard deviation of the window; percentile = share of the window at or below the last. Click a row to chart it. Curves: CRVP")));
    status(v, d, 24 * 60, t("valor relativo e posicionamento", "relative value and positioning"));
    v.setExport(() => ({ name: "rvp", header: ["id", "name", "unit", "date", "last", "avg_1y", "z_1y", "z_5y", "pctile_5y"],
      rows: d.rows.map((r) => [r.id, name(r), r.unit, r.date, r.last, r.avg_1y, r.z_1y, r.z_5y, r.pctile_5y]) }));
  });
}

// ------------------------------------------------------------------ arbitrage calculator

const COST_KEY = "pbb.energy.arb";

interface Spread { id: string; last: number | null }

/** What each arbitrage leaves after the reader's own freight, liquefaction and pipeline assumptions. Loads itself. */
export function arbitragePanel(v: View, spreads: Spread[]): HTMLElement {
  const costs: Costs = { ...COSTS, ...load<Partial<Costs>>(COST_KEY, {}) };
  const out = el("div", {}, el("div", { class: "nrg-note" }, t("carregando preços de gás…", "loading gas prices…")));
  let hubs: World[] | null = null;
  const by = (id: string) => hubs?.find((h) => h.id === id) ?? null;
  const spread = (id: string) => spreads.find((s) => s.id === id)?.last ?? null;

  const draw = () => {
    if (!hubs) return;
    const henry = (by("HH_SPOT") ?? by("HH_FUT"))?.last ?? null;
    const routes = [
      { route: t("GNL: Golfo dos EUA → Europa (TTF)", "LNG: US Gulf → Europe (TTF)"), dest: by("TTF")?.last ?? null, freight: costs.freightEurope },
      { route: t("GNL: Golfo dos EUA → Ásia (JKM)", "LNG: US Gulf → Asia (JKM)"), dest: by("JKM")?.last ?? null, freight: costs.freightAsia },
      { route: t("GNL: Golfo dos EUA → Reino Unido (SAP)", "LNG: US Gulf → Britain (SAP)"), dest: by("NBP_SPOT")?.last ?? null, freight: costs.freightEurope },
    ].map((r) => ({ ...r, got: lngNetback(henry, r.dest, r.freight, costs) }));
    const moves = [
      { route: t("Petróleo: Golfo → Europa (Brent − WTI)", "Crude: Gulf → Europe (Brent − WTI)"), diff: spread("BRENT_WTI"), cost: costs.crudeFreight, unit: "US$/bbl" },
      { route: t("Gasolina: Golfo → Nova York", "Gasoline: Gulf → New York"), diff: spread("GAS_NY_GC"), cost: costs.pipeline, unit: "US$/gal" },
      { route: t("Diesel: Golfo → Nova York", "Diesel: Gulf → New York"), diff: spread("ULSD_NY_GC"), cost: costs.pipeline, unit: "US$/gal" },
    ];
    fill(out,
      scroll(table(routes, [
        { key: "route", label: t("Rota de GNL (US$/MMBtu)", "LNG route (US$/MMBtu)") },
        { key: "dest", label: t("Preço no destino", "Destination price"), num: true, fmt: (x) => n(x, 2) },
        { key: "delivered", label: t("Custo entregue", "Delivered cost"), num: true, fmt: (_, r) => calc(r.got?.delivered), raw: (r) => r.got?.delivered ?? null },
        { key: "margin", label: t("Margem", "Margin"), num: true, fmt: (_, r) => el("span", { class: "nrg-calc" }, signed(r.got?.margin, 2)), raw: (r) => r.got?.margin ?? null },
        { key: "breakeven", label: t("Frete que zera", "Break-even freight"), num: true, fmt: (_, r) => calc(r.got?.breakevenFreight), raw: (r) => r.got?.breakevenFreight ?? null },
      ], { kit: false })),
      scroll(table(moves, [
        { key: "route", label: t("Rota de líquidos", "Liquids route") },
        { key: "unit", label: t("Unidade", "Unit") },
        { key: "diff", label: t("Diferença de preço", "Price difference"), num: true, fmt: (x) => n(x, 3) },
        { key: "cost", label: t("Transporte", "Transport"), num: true, fmt: (x) => n(x, 3) },
        { key: "margin", label: t("Margem", "Margin"), num: true, fmt: (_, r) => el("span", { class: "nrg-calc" }, signed(arbMargin(r.diff, r.cost), 3)), raw: (r) => arbMargin(r.diff, r.cost) },
      ], { kit: false })),
      el("div", { class: "nrg-note" }, `Henry Hub: ${n(henry, 2)} US$/MMBtu · ${t("custo entregue = Henry × (1 + combustível) + liquefação + frete + regaseificação", "delivered cost = Henry × (1 + fuel) + liquefaction + freight + regasification")}`));
  };

  const field = (key: keyof Costs, label: string, step: string) => {
    const input = el("input", { class: "field sm num", type: "number", step, min: "0", value: String(costs[key]) }) as HTMLInputElement;
    input.addEventListener("change", () => {
      const x = input.valueAsNumber;
      if (!Number.isFinite(x) || x < 0) { input.value = String(costs[key]); return; }
      costs[key] = x;
      save(COST_KEY, costs);
      draw();
    });
    return el("label", {}, label, input);
  };

  void api<{ world: World[] }>("/api/nrgp/hubs", { signal: v.signal, timeoutMs: 180_000 }).then((d) => { hubs = d.world; draw(); })
    .catch((e) => { if (!v.signal.aborted) fill(out, el("div", { class: "empty" }, String((e as Error).message ?? e))); });

  return section(t("Calculadora de arbitragem (premissas suas, editáveis)", "Arbitrage calculator (your own, editable assumptions)"),
    el("div", { class: "nrg-conv" },
      field("fuelPct", t("Gás consumido %", "Fuel gas %"), "1"),
      field("liquefaction", t("Liquefação US$/MMBtu", "Liquefaction US$/MMBtu"), "0.1"),
      field("freightEurope", t("Frete Europa", "Freight Europe"), "0.1"),
      field("freightAsia", t("Frete Ásia", "Freight Asia"), "0.1"),
      field("regas", t("Regaseificação", "Regasification"), "0.1"),
      field("crudeFreight", t("Frete petróleo US$/bbl", "Crude freight US$/bbl"), "0.1"),
      field("pipeline", t("Duto US$/gal", "Pipeline US$/gal"), "0.01")),
    out,
    el("div", { class: "nrg-note" }, t("Índices de frete (Baltic) são pagos: os valores iniciais são premissas de ordem de grandeza, não cotações.",
      "Freight indices (Baltic) are paid data: the starting values are order-of-magnitude assumptions, not quotes.")));
}
