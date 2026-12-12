// OPEC: crude production of OPEC and OPEC+ (EIA estimate), required production and what countries report to JODI.
// Worker opecmarket.py: GET /api/opec.
//   OPEC    OPCA
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, sparkline, table } from "../ui";
import { align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov } from "./energykit";

interface Total { id: string; name_pt: string; name_en: string; month: string | null; mbd: number | null; points: [string, number][] }
interface Country { id: string; name_pt: string; name_en: string; member: boolean; month: string | null; mbd: number | null; y_mbd: number | null;
  jodi_month: string | null; jodi_mbd: number | null; quota_mbd: number | null; quota_estimate_mbd: number | null; quota_estimate_month: string | null;
  gap_mbd: number | null; points: [string, number][] }
interface Data { totals: Total[]; countries: Country[]; forecast_from: string | null; issue: string | null;
  quota: { month: string; published: string; source: string; url: string } }

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
const SHOWN = ["copr_opec", "copr_opecplus", "coprpus", "cops_opec"];

async function screen(v: View) {
  await page<Data & Prov>(v, "EIA STEO · JODI", "/api/opec", (d) => {
    const lines = (ids: string[]) => {
      const g = ids.map((id) => d.totals.find((x) => x.id === id)).filter((x): x is Total => !!x);
      const a = align(g.map((x) => x.points));
      // history solid, forecast dashed: one pair of lines per series
      const cut = d.forecast_from ?? "9999-99";
      return chart({ labels: a.labels, digits: 1, lines: g.flatMap((x, i) => [
        { name: `${name(x)} (mb/d)`, color: COLORS[i], values: a.values[i].map((val, k) => (a.labels[k] < cut ? val : null)) },
        { name: `${name(x)} — ${t("previsão", "forecast")}`, color: COLORS[i], dash: "5 4", values: a.values[i].map((val, k) => (a.labels[k] >= cut ? val : null)) },
      ]) });
    };
    wrap(v,
      stats(...SHOWN.map((id) => d.totals.find((x) => x.id === id)).filter((x): x is Total => !!x)
        .map((x) => stat(`${name(x)} · ${x.month ?? "—"}`, el("span", { class: "nrg-calc" }, `${n(x.mbd, 2)} mb/d`)))),
      section(t("Produção de petróleo bruto: estimativa e previsão da EIA", "Crude oil production: EIA estimate and forecast"),
        el("div", { class: "nrg-two" }, lines(["copr_opec", "copr_opecplus"]), lines(["cops_opec", "padi_opec"]))),
      section(`${t("Por país (mb/d)", "By country (mb/d)")} — ${t("produção exigida para", "required production for")} ${d.quota.month}`,
        scroll(table<Country>(d.countries, [
          { key: "name", label: t("País", "Country"), fmt: (_, r) => name(r), raw: (r) => name(r) },
          { key: "member", label: "OPEP", fmt: (x) => (x ? "●" : "+"), raw: (r) => (r.member ? 1 : 0), headTitle: t("● membro da OPEP; + aliado", "● OPEC member; + partner") },
          { key: "mbd", label: t("EIA (estimativa)", "EIA (estimate)"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
          { key: "month", label: t("Mês", "Month") },
          { key: "y_mbd", label: "Δ 12M", num: true, fmt: (x) => signed(x, 2) },
          { key: "jodi_mbd", label: t("JODI (declarado)", "JODI (reported)"), num: true, fmt: (x) => n(x, 2) },
          { key: "jodi_month", label: t("Mês JODI", "JODI month"), fmt: (x) => x ?? "—" },
          { key: "quota_mbd", label: t("Exigida", "Required"), num: true, fmt: (x) => n(x, 2) },
          { key: "gap_mbd", label: t("Estimativa − exigida", "Estimate − required"), num: true,
            title: (r) => (r.quota_estimate_month ? `${t("estimativa de", "estimate of")} ${r.quota_estimate_month}` : undefined),
            fmt: (x, r) => (x == null ? "—" : el("span", { class: "nrg-calc" }, signed(x, 2), el("small", { class: "nrg-mute" }, ` ${r.quota_estimate_month}`))) },
          { key: "points", label: t("Histórico", "History"), fmt: (_, r) => sparkline(r.points.slice(-36).map((p) => p[1]), 90, 18), raw: () => null },
        ]))),
      el("div", { class: "nrg-note" }, `${t("Produção exigida", "Required production")}: ${d.quota.source} `,
        el("a", { href: d.quota.url, target: "_blank", rel: "noreferrer noopener" }, d.quota.url)),
      notes(d, t("A EIA não prevê país a país: a diferença usa a estimativa mais recente, com o mês ao lado. Não são as 'fontes secundárias' da OPEP",
        "EIA does not forecast country by country: the gap uses the newest estimate, with its month beside it. These are not OPEC's 'secondary sources'")));
    status(v, d, 31 * 24 * 60, `${t("STEO de", "STEO of")} ${d.issue ?? "—"}`);
    v.setExport(() => ({ name: "opep", header: ["country", "month", "eia_mbd", "jodi_month", "jodi_mbd", "required_mbd", "gap_mbd", "gap_month"],
      rows: d.countries.map((r) => [name(r), r.month, r.mbd, r.jodi_month, r.jodi_mbd, r.quota_mbd, r.gap_mbd, r.quota_estimate_month]) }));
  });
}

register({
  name: "OPEC",
  aliases: ["OPCA"],
  title: ["OPEP: produção e cotas", "OPEC: production and quotas"],
  usage: "OPEC",
  examples: ["OPEC"],
  help: [
    "Produção de petróleo bruto da OPEP e da OPEP+: estimativa e previsão da EIA (STEO), capacidade ociosa, o que cada país declara à JODI e a produção exigida do último comunicado da OPEP (tabela fixa, com data e link). A diferença entre estimativa e exigida é calculada aqui.",
    "Crude oil production of OPEC and OPEC+: EIA's estimate and forecast (STEO), spare capacity, what each country reports to JODI and the required production of OPEC's latest announcement (a static table, with date and link). The gap between estimate and required is computed here.",
  ],
  render: (v) => screen(v),
});
