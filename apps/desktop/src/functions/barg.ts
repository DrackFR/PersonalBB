// BARG (worker: barge.py): U.S. grain barge rates (USDA AMS) by Mississippi system location with the year-ago and
// three-year comparison, the forward quotes, US$/t by river segment, cash grain basis by market, and Brazil's ocean
// and truck freight for soybeans.
import "./altdata.css";
import "./agri.css";
import { api, qs } from "../api";
import { register } from "../command";
import { date, num, pct, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, sourceBadge, table, tableExport, type Col } from "../ui";
import { card, chip, gap, lineChart, note, PALETTE, signedNum, signedPct, sourceLine, type Block } from "./altdata";
import { BARG_COMMODITIES, parseBarg, type BargTab } from "./agri-core";

const TABS: [BargTab, string, string, string][] = [["RATES", "Fretes de barcaça", "Barge rates", ""], ["BASIS", "Base física", "Cash basis", "BASE"],
  ["BR", "Frete do Brasil", "Brazil freight", "BRASIL"]];

const statCols = (digits: number, unit: string): Col<any>[] => [
  { key: "name", label: t("Local / rota", "Location / route") },
  { key: "last", label: unit, num: true, fmt: (x) => num(x, digits) },
  { key: "date", label: t("Data", "Date"), fmt: (x) => date(x) },
  { key: "change", label: t("Δ anterior", "Δ previous"), num: true, heat: true, fmt: (x) => signedNum(x, digits) },
  { key: "year_ago", label: t("Há um ano", "A year ago"), num: true, fmt: (x) => (x == null ? "—" : num(x, digits)) },
  { key: "yoy", label: t("a/a", "y/y"), num: true, heat: true, fmt: (x) => signedPct(x) },
  { key: "vs_avg3", label: t("vs. média 3 anos", "vs 3-year avg"), num: true, heat: true, cls: () => "agx-calc", fmt: (x) => signedPct(x),
    headTitle: t("Calculado: mesma semana dos 3 anos anteriores", "Computed: same week of the three prior years") },
  { key: "percentile", label: t("Percentil", "Percentile"), num: true, cls: () => "agx-calc", fmt: (x) => (x == null ? "—" : pct(x, 0)),
    headTitle: t("No período carregado", "Over the loaded period") },
];

/** One line per series over the union of their dates. */
function chartOf(v: View, height: number, rows: any[], fmt: (x: number) => string): Block {
  const dates = [...new Set(rows.flatMap((r) => r.series.map((p: any) => p[0] as string)))].sort();
  return lineChart(v, height, rows.slice(0, PALETTE.length).map((r, i) => {
    const got = new Map<string, number>(r.series);
    return { name: r.name, color: PALETTE[i], dates, values: dates.map((d) => got.get(d) ?? null), width: 1 };
  }), fmt);
}

async function screen(v: View) {
  const p = parseBarg(v.ctx.tails);
  const commodity = BARG_COMMODITIES.find((c) => c[0] === p.commodity)!;
  const go = (tab: BargTab, com: string, years: number | null) =>
    v.retail([...(tab === "BASIS" ? ["BASE", com] : tab === "BR" ? ["BRASIL"] : []), ...(years ? [`${years}Y`] : [])]);
  loading(v, "USDA AMS");
  v.tool.replaceChildren(...TABS.map(([k, pt, en]) => chip(t(pt, en), k === p.tab, () => go(k, p.commodity, p.years))), gap(),
    ...[1, 3, 5].map((y) => chip(`${y}Y`, p.years === y, () => go(p.tab, p.commodity, y))));
  try {
    const path = p.tab === "BASIS" ? "/api/barg/basis" : p.tab === "BR" ? "/api/barg/brazil" : "/api/barg";
    const d = await api(`${path}?${qs({ years: p.years ?? undefined, commodity: p.tab === "BASIS" ? commodity[1] : undefined })}`,
      { signal: v.signal, timeoutMs: 180_000 });
    const body: (Node | null)[] = [], blocks: Block[] = [];
    let rows: any[] = [], cols: Col<any>[] = [], name = "barg";
    const section = (title: string, data: any[], digits: number, unit: string, chartTitle?: string) => {
      if (!data?.length) return;
      const c = statCols(digits, unit);
      if (chartTitle) {
        const chart = chartOf(v, 220, data, (x) => num(x, digits));
        blocks.push(chart);
        body.push(card(chartTitle, chart.wrap));
      }
      body.push(card(title, table(data, c, { fit: true })));
      if (!rows.length) { rows = data; cols = c; }
    };
    if (p.tab === "RATES") {
      section(t("Frete spot por local (% da tarifa de referência)", "Spot rate by location (% of tariff)"), d.spot, 0, "% tarifa",
        t("Frete spot, % da tarifa", "Spot rate, % of tariff"));
      if (d.curve?.length) {
        const curveCols: Col<any>[] = [{ key: "name", label: t("Local", "Location") }, { key: "spot", label: "Spot", num: true, fmt: (x) => num(x, 0) },
          { key: "fwd1", label: t("1 mês", "1 month"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) },
          { key: "fwd3", label: t("3 meses", "3 months"), num: true, fmt: (x) => (x == null ? "—" : num(x, 0)) }];
        body.push(card(t("Curva cotada (% da tarifa)", "Quoted forward rates (% of tariff)"), table(d.curve, curveCols, { fit: true })));
      }
      section(t("US$ por tonelada curta, por trecho", "US$ per short ton, by segment"), d.ton, 2, "US$/st");
      section("Columbia–Snake (US$/t)", d.pnw, 2, "US$/ton");
    } else if (p.tab === "BASIS") {
      name = `barg_basis_${p.commodity}`;
      v.tool.append(gap(), ...BARG_COMMODITIES.map(([k, , pt, en]) => chip(t(pt, en), k === p.commodity, () => go("BASIS", k, p.years))));
      const pick = ["Gulf - Louisiana", "Pacific Northwest", "Illinois", "Iowa"];
      const main = d.markets.filter((m: any) => pick.includes(m.name));
      const chart = chartOf(v, 220, main.length ? main : d.markets.slice(0, 4), (x) => num(x, 2));
      blocks.push(chart);
      body.push(card(`${t("Base: preço físico − futuro (US$/bu)", "Basis: cash bid − futures (US$/bu)")} · ${t(commodity[2], commodity[3])}`, chart.wrap));
      section(t("Por praça", "By market"), d.markets, 2, "US$/bu");
    } else {
      name = "barg_brazil";
      section(`${t("Frete marítimo da soja, trimestral", "Soybean ocean freight, quarterly")} (${d.units.ocean})`, d.ocean, 2, "US$/t",
        d.ocean.length ? t("Frete marítimo (US$/t)", "Ocean freight (US$/t)") : undefined);
      section(`${t("Caminhão, soja exportada", "Truck, exported soybeans")} (${d.units.truck})`, d.truck, 2, "US$", t("Caminhão", "Truck"));
    }
    for (const e of d.errors ?? []) body.push(note(e, "alt-err"));
    body.push(sourceLine({ source: d.source, url: d.url, fetched_at: d.ingested_at, stale: d.stale }, d.fixture,
      t("Grain Transportation Report", "Grain Transportation Report")));
    fill(v.body, el("div", { class: "alt-root" }, ...body));
    for (const b of blocks) b.draw();
    v.setExport(() => tableExport(name, rows, cols));
    v.status({ source: d.source, ingested: d.ingested_at, ...sourceBadge(d.source, d.ingested_at, 60 * 24 * 7, d.stale) });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "BARG",
  title: ["Frete de barcaças de grãos", "Grain barge rates"],
  usage: "BARG [BASE [SOJA|MILHO|SRW|HRW|HRS|SORGO] | BRASIL] [3Y]",
  tails: ["BASE", "BRASIL", "SOJA", "MILHO", "SRW", "HRW", "HRS", "SORGO", "1Y", "3Y", "5Y"],
  examples: ["BARG", "BARG BASE MILHO", "BARG BRASIL"],
  help: [
    "Fretes de barcaça de grãos no sistema do rio Mississippi (USDA AMS, semanal): % da tarifa e US$ por tonelada curta por local, cotações de 1 e 3 meses, rio Columbia–Snake, comparação com um ano antes e com a média de 3 anos (calculada). BASE mostra o preço físico menos o futuro por praça (Golfo, interior) e BRASIL o frete marítimo para a China e a Alemanha e o caminhão da soja exportada.",
    "Grain barge rates of the Mississippi River system (USDA AMS, weekly): % of tariff and US$ per short ton by location, 1- and 3-month quotes, Columbia–Snake, against a year before and the 3-year average (computed). BASE shows cash bid minus futures by market (Gulf, interior) and BRASIL the ocean freight to China and Germany and the truck rate of exported soybeans.",
  ],
  render: (v) => screen(v),
});
