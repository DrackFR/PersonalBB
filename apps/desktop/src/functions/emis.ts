// EMIS: greenhouse gases by country, region and sector. EMNA: North America. EMIT: emitting companies and facilities.
// Worker emissions.py: GET /api/emis/regions|na, /api/emit, /api/emit/<ticker>.
//   EMIS [ISO3]    EMNA    [ticker] EMIT [search words]
import { qs } from "../api";
import { register } from "../command";
import { t } from "../format";
import type { View } from "../types";
import { el, sparkline, table } from "../ui";
import {
  chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov,
} from "./energykit";

interface Total { code: string; name: string; name_pt?: string; name_en?: string; year: number; mt: number; y_pct: number | null; y10_pct: number | null;
  share: number | null; points: [number, number][] }
interface Sector { id: string; name_pt: string; name_en: string; mt: number; share: number | null; points: [number, number][] }
interface Regions extends Prov { code: string; regions: Total[]; countries: Total[]; selected: Total | null; sectors: Sector[]; year: number | null;
  codes: [string, string][] }
interface Group { name: string; co2e_t: number }
interface Parent { name: string; co2e_t: number; facilities: number; sector: string; states: number }
interface Facility { id: string; name: string; state: string; sector: string; co2e_t: number; share: number; parents: string; lat: number | null; lon: number | null }
interface Na extends Prov { countries: (Total & { sectors: Sector[]; year: number })[];
  us: { year: number; by_state: Group[]; by_sector: Group[]; parents: Parent[]; total_t: number } | null;
  prices: { name: string; currency: string; price: number; usd: number | null; date: string; y_pct: number | null }[] }
interface Emit extends Prov { year: number; query: string | null; sector: string | null; sectors: string[]; parents: Parent[]; facilities: Facility[];
  total_t: number; n_facilities: number; by_sector: Group[]; by_state: Group[] }
interface Company extends Prov { ticker: string; year: number; company: string; parents: string[]; facilities: Facility[]; n_facilities: number;
  co2e_t: number | null; by_sector: Group[]; by_state: Group[] }

const name = (r: { name: string; name_pt?: string; name_en?: string }) => t(r.name_pt ?? r.name, r.name_en ?? r.name);
const mt = (x: number) => n(x / 1e6, 2);
const trend = { key: "points", label: t("Desde 1990", "Since 1990"), fmt: (_: unknown, r: { points: [number, number][] }) => sparkline(r.points.map((p) => p[1]), 90, 18), raw: () => null };

const totalColumns = (label: string) => [
  { key: "name", label, fmt: (_: unknown, r: Total) => name(r), raw: (r: Total) => name(r) },
  { key: "mt", label: "Mt CO2e", num: true, fmt: (x: number) => n(x, 0) },
  { key: "share", label: t("% do mundo", "% of world"), num: true, fmt: (x: number | null) => n(x, 1) },
  { key: "y_pct", label: "1A %", num: true, fmt: (x: number | null) => signed(x, 1) },
  { key: "y10_pct", label: "10A %", num: true, fmt: (x: number | null) => signed(x, 1) },
  { key: "year", label: t("Ano", "Year") },
  trend,
] as any[];

function sectorSection(title: string, sectors: Sector[], year: number | null) {
  const top = sectors.slice(0, 6);
  const years = [...new Set(top.flatMap((s) => s.points.map((p) => p[0])))].sort();
  return section(`${title} — ${t("por setor", "by sector")} (${year ?? "—"})`,
    el("div", { class: "nrg-two" },
      scroll(table<Sector>(sectors, [
        { key: "name", label: t("Setor", "Sector"), fmt: (_, r) => name({ name: r.id, name_pt: r.name_pt, name_en: r.name_en }), raw: (r) => t(r.name_pt, r.name_en) },
        { key: "mt", label: "Mt CO2e", num: true, fmt: (x) => n(x, 1) },
        { key: "share", label: "%", num: true, fmt: (x) => n(x, 1) },
        trend as any,
      ])),
      chart({ labels: years.map(String), digits: 0, height: 250, lines: top.map((s, i) => ({ name: t(s.name_pt, s.name_en), color: COLORS[i % COLORS.length],
        values: years.map((y) => s.points.find((p) => p[0] === y)?.[1] ?? null) })) })));
}

const sectorNote = () => t("Totais: gases de efeito estufa em CO2 equivalente com uso da terra (Jones et al.). Setores: Climate Watch, um ano atrás do total. Via Our World in Data",
  "Totals: greenhouse gases in CO2 equivalent including land use (Jones et al.). Sectors: Climate Watch, one year behind the total. Via Our World in Data");

async function regionsScreen(v: View) {
  const code = v.ctx.tails.map((x) => x.toUpperCase()).find((x) => /^[A-Z]{3}$|^OWID_[A-Z0-9]+$/.test(x)) ?? "OWID_WRL";
  await page<Regions>(v, "Our World in Data", `/api/emis/regions?${qs({ code })}`, (d) => {
    const select = el("select", { class: "field", "aria-label": t("País ou região", "Country or region"), onchange: () => v.retail([(select as HTMLSelectElement).value]) },
      ...d.codes.map(([c, label]) => el("option", { value: c, selected: c === d.code }, label)));
    const s = d.selected;
    wrap(v,
      el("div", { class: "nrg-conv" }, el("label", {}, t("País ou região", "Country or region"), select)),
      s ? stats(stat(`${name(s)} · ${s.year}`, `${n(s.mt, 0)} Mt`, "CO2e"), stat("1A %", signed(s.y_pct, 1)), stat("10A %", signed(s.y10_pct, 1)),
        stat(t("% do mundo", "% of world"), n(s.share, 1))) : null,
      s ? chart({ labels: s.points.map((p) => String(p[0])), digits: 0, lines: [{ name: name(s), color: COLORS[0], values: s.points.map((p) => p[1]) }] }) : null,
      sectorSection(s ? name(s) : d.code, d.sectors, d.year),
      section(t("Regiões", "Regions"), scroll(table<Total>(d.regions, totalColumns(t("Região", "Region")), { onRow: (r) => v.retail([r.code]) }))),
      section(t("Maiores países emissores", "Largest emitting countries"), scroll(table<Total>(d.countries, totalColumns(t("País", "Country")), { onRow: (r) => v.retail([r.code]) }), "tall")),
      notes(d, sectorNote()));
    status(v, d, 31 * 24 * 60, t("dados anuais", "annual data"));
    v.setExport(() => ({ name: "emissoes_paises", header: ["code", "country", "year", "mt_co2e", "y_pct", "y10_pct", "share_world_pct"],
      rows: [...d.regions, ...d.countries].map((r) => [r.code, name(r), r.year, r.mt, r.y_pct, r.y10_pct, r.share]) }));
  });
}

const groups = (title: string, rows: Group[]) => section(title, scroll(table<Group>(rows, [
  { key: "name", label: title }, { key: "co2e_t", label: "Mt CO2e", num: true, fmt: mt },
]), "tall"));
const parentTable = (v: View, rows: Parent[]) => scroll(table<Parent>(rows, [
  { key: "name", label: t("Empresa (controladora declarada)", "Company (reported parent)") },
  { key: "co2e_t", label: "Mt CO2e", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, mt(x)) },
  { key: "facilities", label: t("Instalações", "Facilities"), num: true, fmt: (x) => n(x, 0) },
  { key: "sector", label: t("Setor principal", "Main sector") },
  { key: "states", label: t("Estados", "States"), num: true, fmt: (x) => n(x, 0) },
], { onRow: (r) => v.run(`EMIT ${r.name}`) }), "tall");
const facilityTable = (rows: Facility[]) => scroll(table<Facility>(rows, [
  { key: "name", label: t("Instalação", "Facility") }, { key: "state", label: t("UF", "State") }, { key: "sector", label: t("Setor", "Sector") },
  { key: "co2e_t", label: "Mt CO2e", num: true, fmt: mt },
  { key: "parents", label: t("Controladoras", "Parents"), title: (r) => r.parents },
], { fit: true }), "tall");

const ghgrpNote = () => t("EPA GHGRP: instalações dos EUA acima de 25 mil t CO2e por ano, emissões diretas (sem escopos 2 e 3). Soma por controladora ponderada pela participação, calculada aqui",
  "EPA GHGRP: US facilities above 25,000 t CO2e a year, direct emissions only (no scope 2 or 3). Sum by parent weighted by ownership share, computed here");

async function naScreen(v: View) {
  await page<Na>(v, "Our World in Data · EPA", "/api/emis/na", (d) => {
    const years = d.countries[0]?.points.map((p) => p[0]) ?? [];
    wrap(v,
      stats(...d.countries.map((c) => stat(`${name(c)} · ${c.year}`, `${n(c.mt, 0)} Mt`, `1A ${c.y_pct == null ? "—" : `${n(c.y_pct, 1)}%`}`)),
        d.us ? stat(`GHGRP ${d.us.year}`, `${n(d.us.total_t / 1e9, 2)} Gt`, t("instalações dos EUA", "US facilities")) : null),
      chart({ labels: years.map(String), digits: 0, height: 230, lines: d.countries.map((c, i) => ({ name: name(c), color: COLORS[i],
        values: years.map((y) => c.points.find((p) => p[0] === y)?.[1] ?? null) })) }),
      ...d.countries.map((c) => sectorSection(name(c), c.sectors, c.year)),
      d.us ? el("div", { class: "nrg-two" }, groups(t("EUA por estado", "US by state"), d.us.by_state), groups(t("EUA por setor (GHGRP)", "US by sector (GHGRP)"), d.us.by_sector)) : null,
      d.us ? section(t("Maiores emissoras dos EUA", "Largest US emitters"), parentTable(v, d.us.parents)) : null,
      d.prices.length ? section(t("Preço do carbono na região", "Carbon price in the region"), scroll(table(d.prices, [
        { key: "name", label: t("Sistema", "System") },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x: number, r: any) => `${n(x, 2)} ${r.currency}` },
        { key: "usd", label: "US$", num: true, fmt: (x: number | null) => n(x, 2) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x: number | null) => signed(x, 1) },
        { key: "date", label: t("Data", "Date") },
      ]))) : null,
      notes(d, sectorNote(), ghgrpNote()));
    status(v, d, 31 * 24 * 60, t("emissões anuais e preços de permissões", "annual emissions and allowance prices"));
    v.setExport(() => ({ name: "emissoes_america_do_norte", header: ["country", "sector", "year", "mt_co2e"],
      rows: d.countries.flatMap((c) => c.sectors.map((s) => [name(c), t(s.name_pt, s.name_en), c.year, s.mt])) }));
  });
}

async function companiesScreen(v: View) {
  // "PETR4 EMIT" reaches a function without a security as its first word
  const sec = v.ctx.security ?? (v.ctx.tails[1] === "US" ? `${v.ctx.tails[0]}.US` : v.ctx.tails.find((x) => /^([A-Z]{4}\d{1,2}|[A-Z0-9]+\.US)$/.test(x)));
  if (sec) {
    await page<Company>(v, "EPA GHGRP", `/api/emit/${encodeURIComponent(sec)}`, (d) => {
      wrap(v,
        stats(stat(`${d.company} · ${d.year}`, d.co2e_t == null ? "—" : `${mt(d.co2e_t)} Mt`, "CO2e (EUA / US)"), stat(t("Instalações", "Facilities"), n(d.n_facilities, 0))),
        d.n_facilities ? el("div", { class: "nrg-note" }, `${t("Controladoras casadas pelo nome", "Parents matched by name")}: ${d.parents.join(" · ")}`)
          : el("div", { class: "empty" }, t("Nenhuma instalação dos EUA declarada sob este nome. Ativos no mundo: <ticker> CO2.", "No US facility reported under this name. Assets worldwide: <ticker> CO2.")),
        d.n_facilities ? el("div", { class: "nrg-two" }, groups(t("Por setor", "By sector"), d.by_sector), groups(t("Por estado", "By state"), d.by_state)) : null,
        d.n_facilities ? facilityTable(d.facilities) : null,
        notes(d, ghgrpNote()));
      status(v, d, 92 * 24 * 60, t("inventário anual de instalações", "annual facility inventory"));
      v.setExport(() => ({ name: `emissoes_${d.ticker}`, header: ["facility", "state", "sector", "co2e_t", "share"],
        rows: d.facilities.map((r) => [r.name, r.state, r.sector, r.co2e_t, r.share]) }));
    });
    return;
  }
  const words = v.ctx.tails.join(" ").trim();
  await page<Emit>(v, "EPA GHGRP", `/api/emit?${qs({ q: words })}`, (d) => {
    const field = el("input", { class: "field", type: "search", value: d.query ?? "", placeholder: t("empresa ou instalação", "company or facility"),
      "aria-label": t("Buscar empresa ou instalação", "Search company or facility") }) as HTMLInputElement;
    field.addEventListener("change", () => v.retail(field.value.trim().split(/\s+/).filter(Boolean)));
    wrap(v,
      el("div", { class: "nrg-conv" }, el("label", {}, t("Buscar", "Search"), field)),
      stats(stat(`GHGRP ${d.year}`, `${n(d.total_t / 1e9, 2)} Gt`, "CO2e"), stat(t("Instalações", "Facilities"), n(d.n_facilities, 0))),
      section(t("Empresas, da maior para a menor", "Companies, largest first"), parentTable(v, d.parents)),
      section(d.query ? t("Instalações encontradas", "Facilities found") : t("Maiores instalações", "Largest facilities"), facilityTable(d.facilities)),
      el("div", { class: "nrg-two" }, groups(t("Por setor", "By sector"), d.by_sector), groups(t("Por estado", "By state"), d.by_state)),
      notes(d, ghgrpNote(), t("Empresa listada: <ticker> EMIT. Preço do carbono: CARX MERCADOS", "Listed company: <ticker> EMIT. Carbon price: CARX MARKETS")));
    status(v, d, 92 * 24 * 60, t("inventário anual de instalações", "annual facility inventory"));
    v.setExport(() => ({ name: "emissoes_empresas_eua", header: ["company", "co2e_t", "facilities", "main_sector", "states"],
      rows: d.parents.map((r) => [r.name, r.co2e_t, r.facilities, r.sector, r.states]) }));
  });
}

register({
  name: "EMIS",
  title: ["Emissões por país, região e setor", "Emissions by country, region and sector"],
  usage: "EMIS [ISO3]",
  examples: ["EMIS", "EMIS BRA", "EMIS CHN"],
  help: [
    "Gases de efeito estufa em CO2 equivalente por país e região, a participação no mundo, a variação em 1 e 10 anos e o recorte por setor desde 1990 (Our World in Data). Por empresa: EMIT.",
    "Greenhouse gases in CO2 equivalent by country and region, the share of the world, the change over 1 and 10 years and the sector breakdown since 1990 (Our World in Data). By company: EMIT.",
  ],
  render: (v) => regionsScreen(v),
});

register({
  name: "EMNA",
  title: ["Emissões na América do Norte", "North American emissions"],
  usage: "EMNA",
  examples: ["EMNA"],
  help: [
    "Estados Unidos, Canadá e México por setor, as instalações dos EUA por estado, setor e empresa (EPA GHGRP) e o preço do carbono nos sistemas da região (ICAP).",
    "United States, Canada and Mexico by sector, US facilities by state, sector and company (EPA GHGRP) and the carbon price of the region's trading systems (ICAP).",
  ],
  render: (v) => naScreen(v),
});

register({
  name: "EMIT",
  title: ["Emissões por empresa", "Emissions by company"],
  usage: "[<TICKER>] EMIT [busca]",
  examples: ["EMIT", "XOM US EMIT", "EMIT DUKE ENERGY"],
  help: [
    "Empresas e instalações que mais emitem nos EUA (EPA GHGRP), com busca por nome; com um papel carregado, as instalações declaradas sob o nome da empresa. Preço do carbono: CARX.",
    "The largest emitting companies and facilities in the US (EPA GHGRP), with a name search; with a security loaded, the facilities reported under the company's name. Carbon price: CARX.",
  ],
  render: (v) => companiesScreen(v),
});
