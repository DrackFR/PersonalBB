// CARX: EU carbon price, emissions by country (with the existing Climate TRACE breakdown by sector) and CDM projects.
// Worker carbonmarket.py: GET /api/carx/price|countries|cdm; sectors: GET /api/co2/country/<ISO3>.
//   CARX [PRECO|PAISES|CDM]    EMIS    CDM
import { api } from "../api";
import { register } from "../command";
import { big, t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import {
  chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, tabBar, tabFromTails, wrap, type Prov, type Tab,
} from "./energykit";

interface Price {
  last: { last: number; date: string; d_pct: number | null; w_pct: number | null; m_pct: number | null; ytd_pct: number | null; y_pct: number | null };
  points: [string, number, number | null][];
  years: { year: string; auctions: number; avg: number; min: number; max: number; volume: number | null; revenue: number | null }[];
}
interface Country { code: string; name_pt: string; name_en: string; year: number; mt: number; y_pct: number | null; y5_pct: number | null; per_capita: number | null;
  covered_pct: number | null; tax_pct: number | null; ets_pct: number | null; points: [number, number][] }
interface Top { id: string; name_pt: string; name_en: string; projects: number; reductions: number; issued?: number | null }
interface Project { ref: number | null; title: string; type: string; status: string; reductions: number | null; registered: string | null }
interface Cdm { registered: number; hosts: Top[]; types: Top[]; years: Record<string, number>; issued_by_year: Record<string, number>; issued_total: number; brazil_total: number; brazil: Project[] }
interface Sectors { to: number; sectors: { sector: string; co2e_t: number }[]; source: string }

const TABS: Tab[] = [
  { id: "price", tails: ["PRECO", "PRICE", "EUA"], pt: "Preço (EU ETS)", en: "Price (EU ETS)" },
  { id: "countries", tails: ["PAISES", "COUNTRIES", "EMISSOES"], pt: "Emissões por país", en: "Emissions by country" },
  { id: "cdm", tails: ["CDM"], pt: "Projetos CDM", en: "CDM projects" },
];
const name = (r: { name_pt: string; name_en: string }) => t(r.name_pt, r.name_en);

async function priceTab(v: View) {
  await page<Price & Prov>(v, "EEX", "/api/carx/price", (d) => {
    wrap(v,
      stats(stat(`EUA · ${d.last.date}`, `€ ${n(d.last.last, 2)}`, t("por tCO2, leilão", "per tCO2, auction")),
        stat("1S %", signed(d.last.w_pct, 1)), stat("1M %", signed(d.last.m_pct, 1)), stat(t("Ano %", "YTD %"), signed(d.last.ytd_pct, 1)), stat("12M %", signed(d.last.y_pct, 1))),
      section(t("Preço de fechamento dos leilões primários (€/tCO2)", "Primary auction clearing price (€/tCO2)"),
        chart({ labels: d.points.map((p) => p[0]), height: 260, lines: [{ name: "EUA", color: COLORS[0], values: d.points.map((p) => p[1]) }] })),
      section(t("Por ano", "By year"), scroll(table([...d.years].reverse(), [
        { key: "year", label: t("Ano", "Year") },
        { key: "auctions", label: t("Leilões (dias)", "Auction days"), num: true },
        { key: "avg", label: t("Média €", "Average €"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, n(x, 2)) },
        { key: "min", label: t("Mín. €", "Low €"), num: true, fmt: (x) => n(x, 2) },
        { key: "max", label: t("Máx. €", "High €"), num: true, fmt: (x) => n(x, 2) },
        { key: "volume", label: t("Volume (mi t)", "Volume (Mt)"), num: true, fmt: (x) => (x == null ? "—" : n(x / 1e6, 1)) },
        { key: "revenue", label: t("Arrecadação (€)", "Revenue (€)"), num: true, fmt: (x) => el("span", { class: "nrg-calc" }, big(x, 1)) },
      ]))),
      notes(d, t("Preço do leilão primário da EEX, não do mercado secundário (futuros ICE: GLCO e CT). Sem fonte gratuita para mercado voluntário",
        "EEX primary auction price, not the secondary market (ICE futures: GLCO and CT). No free source for the voluntary market")));
    status(v, d, 24 * 60, t("leilões primários do EU ETS", "EU ETS primary auctions"));
    v.setExport(() => ({ name: "eu_ets", header: ["date", "price_eur", "volume_t"], rows: d.points }));
  });
}

async function countriesTab(v: View) {
  await page<{ rows: Country[] } & Prov>(v, "Our World in Data", "/api/carx/countries", (d) => {
    const host = el("div", {});
    const pick = async (r: Country) => {
      host.dataset.code = r.code;
      const head = `${name(r)} — ${t("emissões de CO2 (Mt)", "CO2 emissions (Mt)")}`;
      const line = chart({ labels: r.points.map((p) => String(p[0])), digits: 0, lines: [{ name: name(r), color: COLORS[0], values: r.points.map((p) => p[1]) }] });
      fill(host, section(head, line));
      if (r.code.length !== 3) return;
      try {
        const s = await api<Sectors>(`/api/co2/country/${r.code}`, { signal: v.signal, timeoutMs: 120_000 });
        if (host.dataset.code !== r.code || !s.sectors.length) return;
        fill(host, section(head, line), section(`${t("Por setor", "By sector")} — Climate TRACE ${s.to} (Mt CO2e)`,
          scroll(table(s.sectors, [{ key: "sector", label: t("Setor", "Sector") }, { key: "co2e_t", label: "Mt CO2e", num: true, fmt: (x) => n(x / 1e6, 1) }]), "tall")));
      } catch (e) {
        if (!v.signal.aborted && host.dataset.code === r.code) fill(host, section(head, line, el("div", { class: "nrg-note" }, `Climate TRACE: ${(e as Error).message ?? e}`)));
      }
    };
    wrap(v,
      host,
      scroll(table<Country>(d.rows, [
        { key: "name", label: t("País", "Country"), fmt: (_, r) => name(r), raw: (r) => name(r) },
        { key: "mt", label: "Mt CO2", num: true, fmt: (x) => n(x, 0) },
        { key: "y_pct", label: "1A %", num: true, fmt: (x) => signed(x, 1) },
        { key: "y5_pct", label: "5A %", num: true, fmt: (x) => signed(x, 1) },
        { key: "per_capita", label: t("t/habitante", "t/capita"), num: true, fmt: (x) => n(x, 1) },
        { key: "covered_pct", label: t("Precificado %", "Priced %"), num: true, fmt: (x) => n(x, 0) },
        { key: "ets_pct", label: "ETS %", num: true, fmt: (x) => n(x, 0) },
        { key: "tax_pct", label: t("Imposto %", "Tax %"), num: true, fmt: (x) => n(x, 0) },
        { key: "year", label: t("Ano", "Year") },
        { key: "points", label: t("Desde 1990", "Since 1990"), fmt: (_, r) => sparkline(r.points.map((p) => p[1]), 90, 18), raw: () => null },
      ], { onRow: (r) => void pick(r) })),
      notes(d, t("Precificado = parcela das emissões sob imposto de carbono ou ETS. Emissões por empresa: <ticker> CO2", "Priced = share of emissions under a carbon tax or an ETS. Emissions by company: <ticker> CO2")));
    const first = d.rows.find((r) => r.code === "BRA") ?? d.rows[0];
    if (first) void pick(first);
    status(v, d, 31 * 24 * 60, t("dados anuais", "annual data"));
    v.setExport(() => ({ name: "co2_paises", header: ["code", "country", "year", "mt_co2", "y_pct", "per_capita", "priced_pct", "ets_pct"],
      rows: d.rows.map((r) => [r.code, name(r), r.year, r.mt, r.y_pct, r.per_capita, r.covered_pct, r.ets_pct]) }));
  });
}

async function cdmTab(v: View) {
  await page<Cdm & Prov>(v, "UNFCCC", "/api/carx/cdm", (d) => {
    const years = Object.keys({ ...d.years, ...d.issued_by_year }).sort();
    const top = (title: string, rows: Top[], issued: boolean) => section(title, scroll(table<Top>(rows, [
      { key: "name", label: title, fmt: (_, r) => name(r), raw: (r) => name(r) },
      { key: "projects", label: t("Projetos", "Projects"), num: true, fmt: (x) => n(x, 0) },
      { key: "reductions", label: t("Reduções previstas/ano (Mt)", "Expected reductions/yr (Mt)"), num: true, fmt: (x) => n(x / 1e6, 1) },
      ...(issued ? [{ key: "issued", label: t("RCEs emitidas (mi)", "CERs issued (M)"), num: true, fmt: (x: number | null) => (x == null ? "—" : n(x / 1e6, 1)) }] : []),
    ])));
    wrap(v,
      stats(stat(t("Atividades registradas", "Registered activities"), n(d.registered, 0)), stat(t("RCEs emitidas", "CERs issued"), big(d.issued_total, 2), t("1 RCE = 1 tCO2e", "1 CER = 1 tCO2e")),
        stat(t("No Brasil", "In Brazil"), n(d.brazil_total, 0))),
      section(t("Registros e emissão de créditos por ano", "Registrations and credit issuance by year"),
        el("div", { class: "nrg-two" },
          chart({ labels: years, digits: 0, lines: [{ name: t("projetos registrados", "projects registered"), color: COLORS[0], values: years.map((y) => d.years[y] ?? null) }] }),
          chart({ labels: years, digits: 0, lines: [{ name: t("RCEs emitidas (mi)", "CERs issued (M)"), color: COLORS[1], values: years.map((y) => (d.issued_by_year[y] == null ? null : d.issued_by_year[y] / 1e6)) }] }))),
      el("div", { class: "nrg-two" }, top(t("País anfitrião", "Host country"), d.hosts, true), top(t("Tipo de projeto", "Project type"), d.types, false)),
      section(t("Projetos registrados no Brasil (maiores primeiro)", "Registered projects in Brazil (largest first)"), scroll(table<Project>(d.brazil, [
        { key: "ref", label: "Ref." }, { key: "title", label: t("Projeto", "Project"), title: (r) => r.title }, { key: "type", label: t("Tipo", "Type") },
        { key: "reductions", label: "tCO2e/ano", num: true, fmt: (x) => (x == null ? "—" : n(x, 0)) },
        { key: "registered", label: t("Registro", "Registered") }, { key: "status", label: t("Situação", "Status") },
      ], { fit: true }), "tall")),
      notes(d, t("Mecanismo de Desenvolvimento Limpo do Protocolo de Quioto; o registro quase parou depois de 2012. Projetos Verra e Gold Standard não entram",
        "Clean Development Mechanism of the Kyoto Protocol; registration almost stopped after 2012. Verra and Gold Standard projects are not included")));
    status(v, d, 7 * 24 * 60, t("base de projetos do CDM", "CDM project database"));
    v.setExport(() => ({ name: "cdm_brasil", header: ["ref", "title", "type", "status", "reductions_tco2e_year", "registered"],
      rows: d.brazil.map((p) => [p.ref, p.title, p.type, p.status, p.reductions, p.registered]) }));
  });
}

const SCREENS: Record<string, (v: View) => Promise<void>> = { price: priceTab, countries: countriesTab, cdm: cdmTab };

async function screen(v: View, start: string) {
  const tab = tabFromTails(TABS, v.ctx.tails, start);
  tabBar(v, TABS, tab);
  await SCREENS[tab](v);
}

register({
  name: "CARX",
  aliases: ["ENVR", "EMIT"],
  title: ["Carbono: preço, emissões e projetos", "Carbon: price, emissions and projects"],
  tails: ["PRECO", "PRICE", "EUA", "PAISES", "COUNTRIES", "EMISSOES", "CDM"],
  usage: "CARX [PRECO | PAISES | CDM]",
  examples: ["CARX", "CARX PAISES", "CARX CDM"],
  help: [
    "Mercado de carbono: preço dos leilões primários de permissões do EU ETS (EEX) com médias e arrecadação por ano; emissões de CO2 por país, por habitante e a parcela já precificada (Our World in Data), com o recorte por setor do Climate TRACE; e a base de projetos do Mecanismo de Desenvolvimento Limpo (UNFCCC). Emissões por empresa: <ticker> CO2. Não há fonte gratuita para mercado voluntário nem notas ESG.",
    "Carbon market: price of the primary auctions of EU ETS allowances (EEX) with yearly averages and revenue; CO2 emissions by country, per capita and the share already priced (Our World in Data), with Climate TRACE's sector breakdown; and the Clean Development Mechanism project database (UNFCCC). Emissions by company: <ticker> CO2. There is no free source for the voluntary market or for ESG scores.",
  ],
  render: (v) => screen(v, "price"),
});

register({
  name: "EMIS",
  aliases: ["EMNA"],
  title: ["Emissões por país", "Emissions by country"],
  usage: "EMIS",
  examples: ["EMIS"],
  help: [
    "Emissões de CO2 por país e por habitante, a parcela sob imposto de carbono ou ETS e o recorte por setor (Climate TRACE). Abre a aba de emissões do CARX.",
    "CO2 emissions by country and per capita, the share under a carbon tax or an ETS and the sector breakdown (Climate TRACE). Opens the emissions tab of CARX.",
  ],
  render: (v) => screen(v, "countries"),
});

register({
  name: "CDM",
  title: ["Projetos de carbono (CDM)", "Carbon projects (CDM)"],
  usage: "CDM",
  examples: ["CDM"],
  help: [
    "Projetos registrados no Mecanismo de Desenvolvimento Limpo da ONU e créditos (RCEs) emitidos, por país, tipo e ano, com a lista do Brasil. Abre a aba CDM do CARX.",
    "Projects registered under the UN Clean Development Mechanism and credits (CERs) issued, by country, type and year, with Brazil's list. Opens the CDM tab of CARX.",
  ],
  render: (v) => screen(v, "cdm"),
});
