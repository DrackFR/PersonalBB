// CRVP (worker: commrv.py): commodity relative value — crush margin, price ratios and spreads, and the Brazil parities,
// each with its percentile and z-score in its own history. Every value is computed in-house (italics).
import "./altdata.css";
import "./agri.css";
import { api } from "../api";
import { register } from "../command";
import { date, num, pct, signClass, t } from "../format";
import type { View } from "../types";
import { el, fill, loading, showError, table, tableExport, type Col } from "../ui";
import { card, kpi, lineChart, note, PALETTE, signedNum } from "./altdata";
import { ratioKind } from "./agri-core";

const valueText = (x: number | null | undefined, unit: string) =>
  x == null ? "—" : ratioKind(unit) === "pct" ? pct(x, 1) : num(x, Math.abs(x) >= 100 ? 1 : 3);
const bar = (x: number | null) => (x == null ? "—"
  : el("span", {}, el("span", { class: "agx-pctl" }, el("i", { style: { width: `${Math.round(x * 100)}%` } })), pct(x, 0)));
const period = (d: string | null) => (!d ? "—" : d.length === 7 ? `${d.slice(5)}/${d.slice(0, 4)}` : date(d));

async function screen(v: View) {
  loading(v, "Yahoo / Banco Mundial / ANP");
  const picked = v.ctx.tails[0]?.toLowerCase();
  try {
    const d = await api("/api/crvp", { signal: v.signal, timeoutMs: 180_000 });
    const item = d.items.find((i: any) => i.id === picked) ?? d.items[0];
    const name = (r: any) => t(r.pt, r.en);
    const cols: Col<any>[] = [
      { key: "name", label: t("Relação", "Ratio"), raw: (r) => name(r), cls: () => "", fmt: (_x, r) => name(r), title: (r) => t(r.formula_pt, r.formula_en) },
      { key: "group", label: t("Grupo", "Group") },
      { key: "value", label: t("Atual", "Latest"), num: true, cls: () => "agx-calc", fmt: (x, r) => `${valueText(x, r.unit)}${ratioKind(r.unit) === "pct" ? "" : ` ${r.unit}`}` },
      { key: "date", label: t("Data", "Date"), fmt: (x) => period(x) },
      { key: "pct", label: t("Percentil (todo)", "Percentile (all)"), num: true, fmt: (x) => bar(x) },
      { key: "pct5", label: t("Percentil (5 anos)", "Percentile (5 years)"), num: true, fmt: (x) => bar(x) },
      { key: "z", label: "z", num: true, heat: true, fmt: (x) => signedNum(x, 2) },
      { key: "mean", label: t("Média", "Mean"), num: true, fmt: (x, r) => valueText(x, r.unit) },
    ];
    const body: (Node | null)[] = [
      card(t("Valor relativo (clique para ver o histórico)", "Relative value (click for the history)"),
        table(d.items, cols, { fit: true, onRow: (r: any) => v.retail([r.id.toUpperCase()]), rowClass: (r: any) => (r.id === item.id ? "sel" : "") })),
    ];
    const scale = ratioKind(item.unit) === "pct" ? 100 : 1;
    let chart: { wrap: HTMLElement; draw: () => void } | null = null;
    if (item.series.length > 1) {
      const dates = item.series.map((p: any) => p[0]);
      chart = lineChart(v, 240, [
        { name: name(item), color: PALETTE[0], dates, values: item.series.map((p: any) => p[1] * scale) },
        { name: t("Média do período", "Period mean"), color: PALETTE[2], dates, values: dates.map(() => (item.mean == null ? null : item.mean * scale)), dashed: true },
      ], (x) => (scale === 100 ? `${num(x, 1)}%` : num(x, 2)));
      body.push(card(`${name(item)} · ${item.freq} · ${period(item.first)} – ${period(item.date)}`, chart.wrap));
    }
    body.push(el("div", { class: "kpis sm alt-kpis" },
      kpi(name(item), valueText(item.value, item.unit), `${period(item.date)} · ${item.source}`, "agx-calc"),
      kpi(t("Mínimo / máximo", "Low / high"), item.min == null ? "—" : `${valueText(item.min, item.unit)} / ${valueText(item.max, item.unit)}`, `n = ${item.n}`),
      item.equivalent_usc_lb != null
        ? kpi(t("Etanol em açúcar equivalente", "Ethanol in sugar equivalent"), `${num(item.equivalent_usc_lb, 2)} US¢/lb`,
              `SB ${num(item.sugar_usc_lb, 2)} · ETH R$ ${num(item.ethanol_brl_m3, 0)}/m³ · PTAX ${num(item.usdbrl, 4)}`, signClass(item.value))
        : kpi(t("Fórmula", "Formula"), t(item.formula_pt, item.formula_en), item.inputs.join(" · "))));
    body.push(note(t("Calculado aqui. Futuros contínuos do Yahoo (sem ajuste na rolagem); Pink Sheet do Banco Mundial; preços de bomba da ANP. Posições de fundos: COT (CFTC).",
      "Computed in-house. Yahoo continuous futures (not adjusted at rolls); World Bank Pink Sheet; ANP pump prices. Fund positioning: COT (CFTC).")));
    body.push(el("div", { class: "alt-src" }, el("button", { type: "button", class: "chip", onclick: () => v.run("CFTC") }, "CFTC"),
      el("button", { type: "button", class: "chip", onclick: () => v.run("AGRI SOJA MKT") }, "AGRI"),
      d.fixture ? el("span", { class: "badge fixture" }, "FIXTURE") : null));
    for (const e of d.errors) body.push(note(e, "alt-err"));
    fill(v.body, el("div", { class: "alt-root" }, ...body));
    chart?.draw();
    v.setExport(() => tableExport("crvp", d.items.map((i: any) => ({ ...i, name: name(i) })), cols));
    v.status({ source: d.fixture ? "FIXTURE" : "Yahoo / World Bank / ANP", event: item.date });
  } catch (e) {
    showError(v, e);
  }
}

register({
  name: "CRVP",
  title: ["Valor relativo de commodities", "Commodity relative value"],
  usage: "CRVP [soy_crush|cattle_corn|pump_parity|…]",
  examples: ["CRVP"],
  help: [
    "Margem de esmagamento da soja, relações soja/milho, trigo/milho, boi/milho, café arábica/robusta, ouro/prata, Brent−WTI, insumos sobre grãos, paridade etanol/gasolina e prêmio do açúcar sobre o etanol: valor atual, percentil e z-score no histórico (todo e 5 anos) e gráfico. Tudo calculado internamente com futuros, Banco Mundial e ANP.",
    "Soybean crush margin, soy/corn, wheat/corn, cattle/corn, arabica/robusta, gold/silver, Brent−WTI, inputs over grains, ethanol/gasoline parity and the sugar premium over ethanol: latest value, percentile and z-score in the history (all and 5 years) and a chart. All computed in-house from futures, the World Bank and ANP.",
  ],
  render: (v) => screen(v),
});
