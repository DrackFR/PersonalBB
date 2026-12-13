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
interface Compare { id: string; name_pt: string; name_en: string; member: boolean; eia: (number | null)[]; jodi: (number | null)[];
  diff_mbd: number | null; diff_month: string | null; required_mbd: number | null; eia_month: string | null; eia_pct: number | null;
  jodi_month: string | null; jodi_pct: number | null }
interface Sources { months: string[]; rows: Compare[]; members_eia: (number | null)[]; members_jodi: (number | null)[];
  members_reporting: number[]; members: number }
interface Survey { date: string | null; agency: string | null; title: string; url: string | null; domain: string | null;
  change_kbd: number | null; level_mbd: number | null }
interface Data { totals: Total[]; countries: Country[]; compare: Sources; surveys: Survey[]; forecast_from: string | null; issue: string | null;
  quota: { month: string; published: string; source: string; url: string } }

const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);
const SHOWN = ["copr_opec", "copr_opecplus", "coprpus", "cops_opec"];

/** The sources side by side by member and month: EIA's estimate over the JODI report. */
function sourcesSection(c: Sources) {
  const pair = (eia: number | null, jodi: number | null) =>
    el("span", {}, el("span", { class: "nrg-calc" }, n(eia, 2)), el("small", { class: "nrg-mute" }, ` / ${n(jodi, 2)}`));
  const pct = (x: number | null, month: string | null) =>
    (x == null ? "—" : el("span", { class: "nrg-calc" }, `${n(x, 0)}%`, el("small", { class: "nrg-mute" }, ` ${month ?? ""}`)));
  const total: Compare = { id: "TOTAL", name_pt: "Total dos membros", name_en: "Members total", member: true,
    eia: c.members_eia, jodi: c.members_jodi, diff_mbd: null, diff_month: null, required_mbd: null, eia_month: null, eia_pct: null,
    jodi_month: null, jodi_pct: null };
  const cols = [
    { key: "name", label: t("País", "Country"), fmt: (_: unknown, r: Compare) => name(r), raw: (r: Compare) => name(r) },
    ...c.months.map((month, i) => ({ key: `m${i}`, label: month, num: true,
      headTitle: t("EIA (estimativa) / JODI (declarado), mb/d", "EIA (estimate) / JODI (reported), mb/d"),
      fmt: (_: unknown, r: Compare) => pair(r.eia[i], r.jodi[i]), raw: (r: Compare) => r.eia[i] })),
    { key: "diff_mbd", label: "EIA − JODI", num: true, headTitle: t("No mês mais recente com as duas fontes", "In the newest month with both sources"),
      fmt: (x: number | null, r: Compare) => (x == null ? "—" : el("span", { class: "nrg-calc" }, signed(x, 2), el("small", { class: "nrg-mute" }, ` ${r.diff_month}`))) },
    { key: "required_mbd", label: t("Exigida", "Required"), num: true, fmt: (x: number | null) => n(x, 2) },
    { key: "eia_pct", label: t("EIA / exigida", "EIA / required"), num: true, fmt: (x: number | null, r: Compare) => pct(x, r.eia_month) },
    { key: "jodi_pct", label: t("JODI / exigida", "JODI / required"), num: true, fmt: (x: number | null, r: Compare) => pct(x, r.jodi_month) },
  ];
  return section(t("Fontes lado a lado por país (mb/d): EIA / JODI", "Sources side by side by country (mb/d): EIA / JODI"),
    scroll(table<Compare>(c.rows, cols, { footer: [{ rows: [total] }] })),
    el("div", { class: "nrg-note" }, `${t("Membros que declararam à JODI por mês", "Members reporting to JODI by month")}: ` +
      c.months.map((month, i) => `${month} ${c.members_reporting[i]}/${c.members}`).join(" · ")));
}

/** The monthly production surveys as headlines report them; the figure is read from the title. */
function surveysSection(rows: Survey[]) {
  const link = (r: Survey) => (r.url ? el("a", { href: r.url, target: "_blank", rel: "noreferrer noopener" }, r.title) : r.title);
  return section(t("Sondagens de produção na imprensa (3 meses, GDELT)", "Production surveys in the press (3 months, GDELT)"),
    rows.length
      ? scroll(table<Survey>(rows, [
        { key: "date", label: t("Data", "Date"), fmt: (x) => x ?? "—" },
        { key: "agency", label: t("Fonte citada", "Source named"), fmt: (x) => x ?? "—" },
        { key: "change_kbd", label: t("Variação (mil b/d)", "Change (kb/d)"), num: true, fmt: (x) => (x == null ? "—" : el("span", { class: "nrg-calc" }, signed(x, 0))) },
        { key: "level_mbd", label: t("Nível (mb/d)", "Level (mb/d)"), num: true, fmt: (x) => (x == null ? "—" : el("span", { class: "nrg-calc" }, n(x, 2))) },
        { key: "title", label: t("Manchete", "Headline"), fmt: (_, r) => link(r), raw: (r) => r.title },
        { key: "domain", label: t("Veículo", "Outlet"), fmt: (x) => x ?? "—" },
      ]))
      : el("div", { class: "nrg-note" }, t("Nenhuma manchete sobre sondagens no período.", "No survey headline in the period.")),
    el("div", { class: "nrg-note" }, t("Números lidos do título (aproximados): abra o link para conferir os países e o mês.",
      "Figures read from the title (approximate): open the link to check the countries and month.")));
}

async function screen(v: View) {
  await page<Data & Prov>(v, "EIA STEO · JODI · GDELT", "/api/opec", (d) => {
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
      sourcesSection(d.compare),
      surveysSection(d.surveys ?? []),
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
      el("div", { class: "nrg-note" }, t("A média de 'fontes secundárias' da OPEP sai no relatório mensal, que recusa leitura automática (a EIA é uma dessas fontes; as sondagens da imprensa acima citam outras): ", "OPEC's 'secondary sources' average is in its monthly report, which refuses automated reading (EIA is one of those sources; the press surveys above quote others): "),
        el("a", { href: "https://publications.opec.org/momr", target: "_blank", rel: "noreferrer noopener" }, "OPEC MOMR")),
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
    "Produção de petróleo bruto da OPEP e da OPEP+: estimativa e previsão da EIA (STEO), capacidade ociosa, o que cada país declara à JODI, as duas fontes lado a lado por país e mês, as sondagens de produção publicadas na imprensa (Reuters, Platts, Argus, Bloomberg) e a produção exigida do último comunicado da OPEP (tabela fixa, com data e link). A diferença entre estimativa e exigida é calculada aqui.",
    "Crude oil production of OPEC and OPEC+: EIA's estimate and forecast (STEO), spare capacity, what each country reports to JODI, both sources side by side by country and month, the production surveys the press publishes (Reuters, Platts, Argus, Bloomberg) and the required production of OPEC's latest announcement (a static table, with date and link). The gap between estimate and required is computed here.",
  ],
  render: (v) => screen(v),
});
