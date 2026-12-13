// PVMO: solar photovoltaic module prices from public trade and shipment statistics. Worker solarpv.py: GET /api/pvmo.
//   PVMO
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, sparkline, table } from "../ui";
import {
  align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov,
} from "./energykit";

interface Series { id: string; name_pt: string; name_en: string; unit: string; computed: boolean; points: [string, number][]; last: number | null;
  date: string | null; y_pct: number | null }
interface Data extends Prov { series: Series[]; imports_br: { month: string; usd_kg: number; usd_m: number | null; kt: number | null }[];
  exports_cn: { year: string; usd_kg: number; usd_bn: number | null; kt: number | null }[]; watts_per_kg: number; eia_end: string | null;
  links: { name: string; url: string }[] }

const name = (r: Series) => t(r.name_pt, r.name_en);
const value = (s: Series) => el("span", { class: s.computed ? "nrg-calc" : "" }, `${n(s.last, s.unit === "US$/Wp" ? 3 : 2)} ${s.unit}`);

async function screen(v: View) {
  await page<Data>(v, "EIA · Comex Stat · UN Comtrade", "/api/pvmo", (d) => {
    const block = (ids: string[], title: string, digits: number) => {
      const mine = d.series.filter((s) => ids.includes(s.id));
      if (!mine.length) return null;
      const a = align(mine.map((s) => s.points));
      return section(title, chart({ labels: a.labels, digits, height: 220, lines: mine.map((s, i) => ({ name: name(s), color: COLORS[i], values: a.values[i] })) }));
    };
    wrap(v,
      stats(...d.series.filter((s) => s.unit === "US$/Wp" && s.last != null).map((s) => stat(`${name(s)} · ${s.date}`, value(s)))),
      scroll(table<Series>(d.series, [
        { key: "name", label: t("Série", "Series"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "last", label: t("Último", "Latest"), num: true, fmt: (_, r) => value(r) },
        { key: "date", label: t("Período", "Period") },
        { key: "y_pct", label: t("12 meses %", "12 months %"), num: true, fmt: (x) => signed(x, 1) },
        { key: "points", label: t("Tendência", "Trend"), fmt: (_, r) => sparkline(r.points.slice(-60).map((p) => p[1]), 110, 18), raw: () => null },
      ])),
      block(["br_wp", "cn_wp", "eia_m"], t("Preço por watt (US$/Wp; meses e anos no mesmo eixo)", "Price per watt (US$/Wp; months and years on one axis)"), 3),
      block(["world"], t("Custo mundial do módulo (US$/Wp)", "World module cost (US$/Wp)"), 2),
      el("div", { class: "nrg-two" },
        d.imports_br.length ? section(t("Importações brasileiras de módulos (NCM 85414300)", "Brazilian module imports (NCM 85414300)"), scroll(table([...d.imports_br].reverse(), [
          { key: "month", label: t("Mês", "Month") }, { key: "usd_kg", label: "US$/kg", num: true, fmt: (x: number) => el("span", { class: "nrg-calc" }, n(x, 2)) },
          { key: "usd_m", label: "US$ mi (FOB)", num: true, fmt: (x: number | null) => n(x, 1) }, { key: "kt", label: "kt", num: true, fmt: (x: number | null) => n(x, 1) },
        ]), "tall")) : null,
        d.exports_cn.length ? section(t("Exportações chinesas de módulos (HS 854143)", "Chinese module exports (HS 854143)"), scroll(table([...d.exports_cn].reverse(), [
          { key: "year", label: t("Ano", "Year") }, { key: "usd_kg", label: "US$/kg", num: true, fmt: (x: number) => el("span", { class: "nrg-calc" }, n(x, 2)) },
          { key: "usd_bn", label: "US$ bi (FOB)", num: true, fmt: (x: number | null) => n(x, 1) }, { key: "kt", label: "kt", num: true, fmt: (x: number | null) => n(x, 0) },
        ]), "tall")) : null),
      el("div", { class: "nrg-note" }, ...d.links.flatMap((l) => [el("a", { href: l.url, target: "_blank", rel: "noreferrer noopener" }, l.name), " · "])),
      notes(d, t(`US$/Wp estimado = US$/kg ÷ ${d.watts_per_kg} W por kg (aproximação para módulos cristalinos com moldura e vidro). Não é cotação à vista: os índices diários de polissilício, wafer e célula são pagos. A série mensal da EIA terminou em ${d.eia_end ?? "—"}`,
        `Estimated US$/Wp = US$/kg ÷ ${d.watts_per_kg} W per kg (an approximation for framed glass crystalline modules). Not a spot quote: daily polysilicon, wafer and cell indices are paid. The EIA monthly series ended in ${d.eia_end ?? "—"}`)));
    status(v, d, 31 * 24 * 60, t("preços de módulos (comércio exterior e embarques)", "module prices (trade and shipments)"));
    v.setExport(() => ({ name: "pv_modulos", header: ["series", "period", "value", "unit"], rows: d.series.flatMap((s) => s.points.map((p) => [s.id, p[0], p[1], s.unit])) }));
  });
}

register({
  name: "PVMO",
  title: ["Preço de módulos solares", "Solar module prices"],
  usage: "PVMO",
  examples: ["PVMO"],
  help: [
    "Preço de módulos fotovoltaicos em fontes públicas: importações do Brasil (Comex Stat) e exportações da China (UN Comtrade) em US$ por kg e por watt estimado, o valor médio dos embarques dos EUA (EIA) e o custo mundial de longo prazo.",
    "Photovoltaic module prices from public sources: Brazil's imports (Comex Stat) and China's exports (UN Comtrade) per kg and per estimated watt, the average value of US shipments (EIA) and the long-run world cost.",
  ],
  render: (v) => screen(v),
});
