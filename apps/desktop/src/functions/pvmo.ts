// PVMO: solar chain spot prices (InfoLink's public weekly page) and module trade and shipment statistics. Worker solarpv.py: GET /api/pvmo.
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
interface Quote { stage: string; unit: string; item: string; currency: string; high: number | null; low: number | null; avg: number; chg_pct: number | null }
interface Head { id: string; name_pt: string; name_en: string; item: string; unit: string; currency: string; avg: number; chg_pct: number | null }
interface Spot { date: string; rows: Quote[]; headlines: Head[]; history: Record<string, [string, number][]>; source: string; url: string }
interface Data extends Prov { spot: Spot | null; series: Series[]; imports_br: { month: string; usd_kg: number; usd_m: number | null; kt: number | null }[];
  exports_cn: { year: string; usd_kg: number; usd_bn: number | null; kt: number | null }[]; watts_per_kg: number; eia_end: string | null;
  links: { name: string; url: string }[] }

const name = (r: Series) => t(r.name_pt, r.name_en);
const money = (avg: number, currency: string, unit: string) => `${n(avg, avg >= 10 ? 2 : 3)} ${currency === "RMB" ? "RMB" : currency === "EUR" ? "EUR" : "US$"}/${unit}`;

function spotSection(s: Spot | null) {
  if (!s) return el("div", { class: "empty" }, t("Cotações semanais da InfoLink indisponíveis agora.", "InfoLink weekly quotes are unavailable right now."));
  const series = s.headlines.map((h) => ({ head: h, points: s.history[h.item] ?? [] })).filter((x) => x.points.length > 1);
  return section(`${t("Preços à vista semanais da cadeia solar (InfoLink)", "Weekly spot prices of the solar chain (InfoLink)")} · ${s.date}`,
    stats(...s.headlines.map((h) => stat(t(h.name_pt, h.name_en), money(h.avg, h.currency, h.unit), signed(h.chg_pct, 1, "%"), h.item))),
    scroll(table<Quote>(s.rows, [
      { key: "stage", label: t("Elo", "Stage") },
      { key: "item", label: t("Item", "Item") },
      { key: "avg", label: t("Média", "Average"), num: true, fmt: (x: number, r) => money(x, r.currency, r.unit) },
      { key: "low", label: t("Mínimo", "Low"), num: true, fmt: (x: number | null) => n(x, 3) },
      { key: "high", label: t("Máximo", "High"), num: true, fmt: (x: number | null) => n(x, 3) },
      { key: "chg_pct", label: t("Semana %", "Week %"), num: true, fmt: (x) => signed(x, 1) },
    ]), "tall"),
    ...series.map((x) => section(`${t(x.head.name_pt, x.head.name_en)} (${x.head.currency || "US$"}/${x.head.unit})`,
      chart({ labels: x.points.map((p) => p[0]), digits: 3, height: 160, lines: [{ name: t(x.head.name_pt, x.head.name_en), color: COLORS[0], values: x.points.map((p) => p[1]) }] }))),
    el("div", { class: "nrg-note" }, el("a", { href: s.url, target: "_blank", rel: "noreferrer noopener" }, s.source),
      t(" · histórico: apenas as semanas que este terminal já leu", " · history: only the weeks this terminal has read")));
}
const value = (s: Series) => el("span", { class: s.computed ? "nrg-calc" : "" }, `${n(s.last, s.unit === "US$/Wp" ? 3 : 2)} ${s.unit}`);

async function screen(v: View) {
  await page<Data>(v, "InfoLink · EIA · Comex Stat · UN Comtrade", "/api/pvmo", (d) => {
    const block = (ids: string[], title: string, digits: number) => {
      const mine = d.series.filter((s) => ids.includes(s.id));
      if (!mine.length) return null;
      const a = align(mine.map((s) => s.points));
      return section(title, chart({ labels: a.labels, digits, height: 220, lines: mine.map((s, i) => ({ name: name(s), color: COLORS[i], values: a.values[i] })) }));
    };
    wrap(v,
      spotSection(d.spot),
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
      notes(d, t(`US$/Wp estimado = US$/kg ÷ ${d.watts_per_kg} W por kg (aproximação para módulos cristalinos com moldura e vidro) e não é cotação. Índices diários, linhas regionais e histórico da InfoLink com cadeado são pagos e não são lidos. A série mensal da EIA terminou em ${d.eia_end ?? "—"}`,
        `Estimated US$/Wp = US$/kg ÷ ${d.watts_per_kg} W per kg (an approximation for framed glass crystalline modules) and is not a quote. Daily indices and InfoLink's padlocked regional rows and history are paid and not read. The EIA monthly series ended in ${d.eia_end ?? "—"}`)));
    status(v, d, 31 * 24 * 60, t("preços de módulos (comércio exterior e embarques)", "module prices (trade and shipments)"));
    v.setExport(() => ({ name: "pv_modulos", header: ["series", "period", "value", "unit"],
      rows: [...(d.spot?.rows.map((r) => [r.item, d.spot!.date, r.avg, `${r.currency}/${r.unit}`] as (string | number)[]) ?? []),
        ...d.series.flatMap((s) => s.points.map((p) => [s.id, p[0], p[1], s.unit] as (string | number)[]))] }));
  });
}

register({
  name: "PVMO",
  title: ["Preços solares: à vista e módulos", "Solar prices: spot and modules"],
  usage: "PVMO",
  examples: ["PVMO"],
  help: [
    "Preços à vista semanais de polissilício, wafer, célula e módulo (página pública da InfoLink) e preço de módulos em estatísticas: importações do Brasil (Comex Stat) e exportações da China (UN Comtrade) em US$ por kg e por watt estimado, embarques dos EUA (EIA) e custo mundial de longo prazo.",
    "Weekly spot prices of polysilicon, wafer, cell and module (InfoLink's public page) and module prices from statistics: Brazil's imports (Comex Stat) and China's exports (UN Comtrade) per kg and per estimated watt, US shipments (EIA) and the long-run world cost.",
  ],
  render: (v) => screen(v),
});
