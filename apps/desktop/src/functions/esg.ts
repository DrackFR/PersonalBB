// ESG: what a company reports about itself, from free sources (no third-party score). Worker esg.py: GET /api/esg/<ticker>.
//   <ticker> ESG
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, table } from "../ui";
import { n, notes, page, scroll, section, stat, stats, status, wrap, type Prov } from "./energykit";

interface Row { group: string; n: number; female_pct?: number | null; black_brown_pct?: number | null; pcd_pct?: number | null; over50_pct?: number | null;
  [key: string]: unknown }
interface Index { index: string; name: string; member: boolean | null; ticker: string | null; weight: number | null; date: string | null }
interface Esg extends Prov { ticker: string; market: "BR" | "US"; name: string | null; year: number | null; indexes: Index[];
  diversity: Record<string, Row[]> | null; scores_note: string;
  ghgrp: { year: number; co2e_t: number | null; parents: string[]; n_facilities: number; by_sector: { name: string; co2e_t: number }[] } | null;
  climate_trace: { total_co2e_t: number | null; assets: number; years: number[]; owners: string[]; by_sector: Record<string, number>; truncated: boolean;
    note?: string | null } | null }

const calc = (x: number | null | undefined, digits = 1) => el("span", { class: "nrg-calc" }, n(x, digits));
const count = (key: string, pt: string, en: string) => ({ key, label: t(pt, en), num: true, fmt: (x: number | null) => n(x, 0) });
const share = (key: string, pt: string, en: string) => ({ key, label: t(pt, en), num: true, fmt: (x: number | null) => calc(x) });
const GROUP = (label: string) => ({ key: "group", label });
const GENDER = [share("female_pct", "Mulheres %", "Women %"), count("female", "Mulheres", "Women"), count("male", "Homens", "Men"), count("nonbinary", "Não binárias", "Non-binary"), count("no_answer", "Sem resposta", "No answer")];
const RACE = [share("black_brown_pct", "Pretos e pardos %", "Black and brown %"), count("white", "Brancos", "White"), count("black", "Pretos", "Black"), count("brown", "Pardos", "Brown"), count("asian", "Amarelos", "Asian"), count("indigenous", "Indígenas", "Indigenous"), count("no_answer", "Sem resposta", "No answer")];
const PCD = [share("pcd_pct", "PcD %", "Disability %"), count("pcd", "PcD", "With disability"), count("not_pcd", "Sem deficiência", "Without"), count("no_answer", "Sem resposta", "No answer")];
const AGE = [share("over50_pct", "Acima de 50 %", "Over 50 %"), count("under30", "Até 30", "Up to 30"), count("from30to50", "30 a 50", "30 to 50"), count("over50", "Acima de 50", "Over 50")];

const TABLES: [string, string, string, object[]][] = [
  ["board_gender", "Administração por gênero", "Management bodies by gender", GENDER],
  ["board_race", "Administração por cor/raça", "Management bodies by race", RACE],
  ["board_pcd", "Administração: pessoas com deficiência", "Management bodies: disability", PCD],
  ["staff_gender", "Empregados por gênero", "Employees by gender", GENDER],
  ["staff_race", "Empregados por cor/raça", "Employees by race", RACE],
  ["staff_pcd", "Empregados com deficiência", "Employees with disability", PCD],
  ["staff_age", "Empregados por idade", "Employees by age", AGE],
  ["region_gender", "Empregados por região e gênero", "Employees by region and gender", GENDER],
  ["region_race", "Empregados por região e cor/raça", "Employees by region and race", RACE],
];

async function screen(v: View) {
  const sec = v.ctx.security!;
  await page<Esg>(v, "CVM · B3 · EPA", `/api/esg/${encodeURIComponent(sec)}`, (d) => {
    const ct = d.climate_trace, gh = d.ghgrp, div = d.diversity;
    wrap(v,
      stats(
        stat(t("Empresa", "Company"), d.name ?? d.ticker, d.market),
        ...d.indexes.map((i) => stat(i.name, i.member == null ? "—" : i.member ? t("Sim", "Yes") : t("Não", "No"), i.member ? `${i.ticker} · ${n((i.weight ?? 0) * 100, 2)}%` : i.date)),
        ct && ct.total_co2e_t != null ? stat(`Climate TRACE ${ct.years.join("/")}`, `${n(ct.total_co2e_t / 1e6, 1)} Mt`, `CO2e · ${ct.assets} ${t("ativos", "assets")}`) : null,
        gh && gh.co2e_t != null ? stat(`EPA GHGRP ${gh.year}`, `${n(gh.co2e_t / 1e6, 1)} Mt`, `CO2e · ${gh.n_facilities} ${t("instalações nos EUA", "US facilities")}`) : null),
      d.market === "BR" && !div ? el("div", { class: "empty" }, t("Sem tabelas de diversidade no Formulário de Referência.", "No diversity tables in the Reference Form.")) : null,
      div ? section(`${t("Diversidade declarada (Formulário de Referência", "Self-declared diversity (Reference Form")} ${d.year})`,
        ...TABLES.filter(([key]) => div[key]?.length).map(([key, pt, en, columns]) => section(t(pt, en),
          scroll(table<Row>(div[key], [GROUP(t("Grupo", "Group")), ...(columns as any[])]))))) : null,
      ct && Object.keys(ct.by_sector).length ? section(t("Emissões dos ativos por setor (Climate TRACE)", "Asset emissions by sector (Climate TRACE)"),
        scroll(table(Object.entries(ct.by_sector).map(([name, co2e_t]) => ({ name, co2e_t })), [
          { key: "name", label: t("Setor", "Sector") }, { key: "co2e_t", label: "Mt CO2e", num: true, fmt: (x: number) => n(x / 1e6, 2) },
        ]))) : null,
      ct?.note ? el("div", { class: "nrg-note" }, ct.note) : null,
      gh?.parents.length ? el("div", { class: "nrg-note" }, `GHGRP: ${gh.parents.join(" · ")}`) : null,
      notes(d, t("Notas ESG de agências (MSCI, Sustainalytics, ISS, S&P) são pagas; nenhuma nota é calculada aqui", "Agency ESG ratings (MSCI, Sustainalytics, ISS, S&P) are paid; no score is made up here"), t("Percentuais sobre quem respondeu, calculados aqui. Cada empresa declara com os seus critérios. Ver também: CO2 (ativos), EMIT (instalações), MGMT (administradores)",
        "Shares over those who answered, computed here. Each company reports on its own basis. See also: CO2 (assets), EMIT (facilities), MGMT (management)")));
    status(v, d, 31 * 24 * 60, t("formulários anuais e inventários", "annual forms and inventories"));
    v.setExport(() => ({ name: `esg_${d.ticker}`, header: ["table", "group", "field", "value"],
      rows: Object.entries(d.diversity ?? {}).flatMap(([key, rows]) => rows.flatMap((r) =>
        Object.entries(r).filter(([f]) => f !== "group").map(([f, value]) => [key, r.group, f, value as number | null]))) }));
  });
}

register({
  name: "ESG",
  title: ["ESG: o que a empresa declara", "ESG: what the company reports"],
  needsSecurity: true,
  usage: "<TICKER> ESG",
  examples: ["PETR4 ESG", "VALE3 ESG", "XOM US ESG"],
  help: [
    "Diversidade declarada na CVM (gênero, cor/raça, deficiência, idade, região), presença nos índices ISE, ICO2 e de governança da B3 e emissões dos ativos (Climate TRACE; EPA para os EUA). Sem notas ESG de agências, que são pagas.",
    "Diversity reported to the CVM (gender, race, disability, age, region), presence in B3's ISE, ICO2 and governance indexes and asset emissions (Climate TRACE; EPA for the US). No agency ESG score: those are paid.",
  ],
  render: (v) => screen(v),
});
