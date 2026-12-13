// ESG: published company assessments (WBA, SBTi, ISS via Yahoo) and what the company itself reports. Worker esg.py:
// GET /api/esg/<ticker>/scores and /api/esg/<ticker>.
//   <ticker> ESG [NOTAS|DECLARADO]
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, table } from "../ui";
import { n, notes, page, scroll, section, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab } from "./energykit";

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

const TABS: Tab[] = [
  { id: "scores", tails: ["NOTAS", "SCORES"], pt: "Notas", en: "Scores" },
  { id: "reported", tails: ["DECLARADO", "REPORTED"], pt: "Declarado", en: "Reported" },
];

interface Peer { rank: number; name: string; country: string; score: number; year: number | null; self: boolean }
interface Wba { covered: boolean; universe: number; license: string; url: string; name?: string; year?: number | null; score?: number; max?: number;
  human_rights?: number | null; decent_work?: number | null; ethics?: number | null;
  peers?: { sector: string; n: number; rank: number; percentile: number | null; average: number; median: number; rows: Peer[] } }
interface Sbti { covered: boolean; universe: number; license: string; url: string; name?: string; near_status?: string; near_class?: string;
  near_year?: number | null; long_status?: string; long_year?: number | null; netzero_status?: string; netzero_year?: number | null; updated?: string | null }
interface Iss { covered: boolean; overall: number | null; audit: number | null; board: number | null; compensation: number | null;
  shareholder_rights: number | null; date: string | null; license: string; url: string }
interface Scores extends Prov { ticker: string; market: "BR" | "US"; name: string | null; wba: Wba | null; sbti: Sbti | null; iss: Iss }

const link = (url: string, label: string) => el("a", { href: url, target: "_blank", rel: "noreferrer noopener" }, label);
const licence = (text: string, url: string) => el("div", { class: "nrg-note" }, link(url, text));
const none = (pt: string, en: string) => el("div", { class: "empty" }, t(pt, en));

function wbaSection(w: Wba | null) {
  const title = t("Nota social (World Benchmarking Alliance, 0 a 20)", "Social score (World Benchmarking Alliance, 0 to 20)");
  if (!w) return section(title, none("A fonte não respondeu.", "The source did not answer."));
  if (!w.covered || !w.peers) return section(title, none(`A empresa não está entre as ${n(w.universe, 0)} avaliadas.`, `The company is not among the ${n(w.universe, 0)} assessed.`), licence(w.license, w.url));
  const p = w.peers;
  return section(`${title} · ${t("avaliação", "assessment")} ${w.year ?? "—"}`,
    stats(
      stat(t("Nota", "Score"), `${n(w.score, 1)} / ${w.max}`, w.name),
      stat(t("Direitos humanos", "Human rights"), `${n(w.human_rights, 1)} / 8`),
      stat(t("Trabalho decente", "Decent work"), `${n(w.decent_work, 1)} / 6`),
      stat(t("Ética", "Acting ethically"), `${n(w.ethics, 1)} / 4`),
      stat(t("Posição no setor", "Rank in sector"), el("span", { class: "nrg-calc" }, `${p.rank} / ${p.n}`), p.sector),
      stat(t("Percentil", "Percentile"), calc(p.percentile, 0), t("pares com nota igual ou menor", "peers scoring the same or less")),
      stat(t("Média / mediana do setor", "Sector average / median"), el("span", { class: "nrg-calc" }, `${n(p.average, 1)} / ${n(p.median, 1)}`))),
    scroll(table<Peer>(p.rows, [
      { key: "rank", label: "#", num: true, fmt: (x: number) => n(x, 0) },
      { key: "name", label: t("Par do setor", "Sector peer"), fmt: (x: string, r) => (r.self ? el("b", {}, x) : x), raw: (r) => r.name },
      { key: "country", label: t("País", "Country") },
      { key: "score", label: t("Nota", "Score"), num: true, fmt: (x: number) => n(x, 1) },
      { key: "year", label: t("Ano", "Year") },
    ]), "tall"),
    licence(w.license, w.url));
}

function sbtiSection(s: Sbti | null) {
  const title = t("Metas climáticas (Science Based Targets)", "Climate targets (Science Based Targets)");
  if (!s) return section(title, none("A fonte não respondeu.", "The source did not answer."));
  if (!s.covered) return section(title, none(`A empresa não aparece entre as ${n(s.universe, 0)} com meta ou compromisso na SBTi.`, `The company is not among the ${n(s.universe, 0)} with an SBTi target or commitment.`), licence(s.license, s.url));
  return section(`${title} · ${s.updated ?? "—"}`,
    stats(
      stat(t("Curto prazo", "Near term"), s.near_status || "—", [s.near_class, s.near_year].filter(Boolean).join(" · ") || null),
      stat(t("Longo prazo", "Long term"), s.long_status || "—", s.long_year ?? null),
      stat("Net zero", s.netzero_status || "—", s.netzero_year ?? null)),
    licence(s.license, s.url));
}

function issSection(i: Iss) {
  const title = t("Governança (ISS QualityScore, 1 = menor risco, 10 = maior)", "Governance (ISS QualityScore, 1 = lowest risk, 10 = highest)");
  if (!i.covered) return section(title, none("Sem nota para este papel: o Yahoo não a traz para listagens da B3.", "No score for this listing: Yahoo carries none for B3."));
  return section(`${title} · ${i.date ?? "—"}`,
    stats(stat(t("Geral", "Overall"), n(i.overall, 0)), stat(t("Auditoria", "Audit"), n(i.audit, 0)), stat(t("Conselho", "Board"), n(i.board, 0)),
      stat(t("Remuneração", "Compensation"), n(i.compensation, 0)), stat(t("Direitos dos acionistas", "Shareholder rights"), n(i.shareholder_rights, 0))),
    licence(i.license, i.url));
}

async function scores(v: View) {
  const sec = v.ctx.security!;
  await page<Scores>(v, "WBA · SBTi · ISS", `/api/esg/${encodeURIComponent(sec)}/scores`, (d) => {
    wrap(v,
      stats(stat(t("Empresa", "Company"), d.name ?? d.ticker, d.market)),
      wbaSection(d.wba), sbtiSection(d.sbti), issSection(d.iss),
      notes(d, t("Notas de MSCI, Sustainalytics, S&P e CDP são pagas ou vedam leitura automática; não são lidas. Posição, percentil, média e mediana são calculados aqui",
        "MSCI, Sustainalytics, S&P and CDP ratings are paid or forbid automated reading; they are not read. Rank, percentile, average and median are computed here")));
    status(v, d, 31 * 24 * 60, t("avaliações publicadas (atualizadas poucas vezes por ano)", "published assessments (updated a few times a year)"));
    v.setExport(() => ({ name: `esg_notas_${d.ticker}`, header: ["provider", "item", "value"], rows: [
      ["WBA", "score_of_20", d.wba?.score ?? null], ["WBA", "assessment_year", d.wba?.year ?? null], ["SBTi", "near_term_status", d.sbti?.near_status ?? null],
      ["SBTi", "near_term_class", d.sbti?.near_class ?? null], ["ISS", "overall", d.iss.overall], ["ISS", "date", d.iss.date],
      ...(d.wba?.peers?.rows.map((r) => ["WBA peer", r.name, r.score] as (string | number | null)[]) ?? []),
    ] }));
  });
}

async function reported(v: View) {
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
      notes(d, t("Dados declarados pela própria empresa; avaliações de terceiros na aba Notas", "Data the company itself reports; third-party assessments are on the Scores tab"), t("Percentuais sobre quem respondeu, calculados aqui. Cada empresa declara com os seus critérios. Ver também: CO2 (ativos), EMIT (instalações), MGMT (administradores)",
        "Shares over those who answered, computed here. Each company reports on its own basis. See also: CO2 (assets), EMIT (facilities), MGMT (management)")));
    status(v, d, 31 * 24 * 60, t("formulários anuais e inventários", "annual forms and inventories"));
    v.setExport(() => ({ name: `esg_${d.ticker}`, header: ["table", "group", "field", "value"],
      rows: Object.entries(d.diversity ?? {}).flatMap(([key, rows]) => rows.flatMap((r) =>
        Object.entries(r).filter(([f]) => f !== "group").map(([f, value]) => [key, r.group, f, value as number | null]))) }));
  });
}

function screen(v: View) {
  const tab = tabFromTails(TABS, v.ctx.tails, "scores");
  tabBar(v, TABS, tab);
  return tab === "reported" ? reported(v) : scores(v);
}

register({
  name: "ESG",
  title: ["ESG: notas e o que a empresa declara", "ESG: scores and what the company reports"],
  needsSecurity: true,
  usage: "<TICKER> ESG [NOTAS | DECLARADO]",
  examples: ["PETR4 ESG", "VALE3 ESG DECLARADO", "XOM US ESG"],
  tails: ["NOTAS", "SCORES", "DECLARADO", "REPORTED"],
  help: [
    "Notas: nota social da World Benchmarking Alliance (0 a 20) com pares do setor, metas climáticas da SBTi e ISS Governance QualityScore (Yahoo; sem B3). Declarado: diversidade informada à CVM, índices ISE, ICO2 e de governança da B3 e emissões dos ativos (Climate TRACE; EPA). Notas MSCI, Sustainalytics, S&P e CDP não são lidas.",
    "Scores: World Benchmarking Alliance social score (0 to 20) with sector peers, SBTi climate targets and ISS Governance QualityScore (Yahoo; none for B3). Reported: diversity reported to the CVM, B3's ISE, ICO2 and governance indexes and asset emissions (Climate TRACE; EPA). MSCI, Sustainalytics, S&P and CDP ratings are not read.",
  ],
  render: (v) => screen(v),
});
