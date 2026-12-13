// CARX tabs added in 2026-12: prices of every emissions trading system (ICAP) and the voluntary market (Berkeley VROD).
// Registers no function (carx.ts does). Worker carbonmarket.py: GET /api/carx/markets|voluntary.
import { t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import {
  chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov,
} from "./energykit";

interface Market { id: number; name: string; currency: string | null; market: "primary" | "secondary"; date: string; price: number; usd: number | null;
  eur: number | null; y_pct: number | null; active: boolean; points: [string, number][]; revenue_usd: [string, number][] }
interface Proxy { symbol: string; name: string; currency: string; last: number; date: string; d_pct: number | null; m_pct: number | null; y_pct: number | null;
  points: [string, number][] }

export async function marketsTab(v: View) {
  await page<{ rows: Market[]; proxies: Proxy[] } & Prov>(v, "ICAP · Yahoo", "/api/carx/markets", (d) => {
    const host = el("div", {});
    const pick = (r: Market) => fill(host, section(`${r.name} — ${r.currency ?? ""} / tCO2`,
      chart({ labels: r.points.map((p) => p[0]), height: 240, lines: [{ name: r.name, color: COLORS[0], values: r.points.map((p) => p[1]) }] })));
    wrap(v,
      host,
      section(t("Sistemas de comércio de emissões", "Emissions trading systems"), scroll(table<Market>(d.rows, [
        { key: "name", label: t("Sistema", "System"), title: (r) => r.name },
        { key: "price", label: t("Preço", "Price"), num: true, fmt: (x, r) => `${n(x, 2)} ${r.currency ?? ""}` },
        { key: "usd", label: "US$", num: true, fmt: (x) => n(x, 2) },
        { key: "eur", label: "€", num: true, fmt: (x) => n(x, 2) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x) => el("span", { class: "nrg-calc" }, signed(x, 1)) },
        { key: "market", label: t("Mercado", "Market"), fmt: (x) => (x === "secondary" ? t("secundário", "secondary") : t("leilão", "auction")) },
        { key: "date", label: t("Data", "Date") },
        { key: "points", label: t("Tendência", "Trend"), fmt: (_, r) => sparkline(r.points.map((p) => p[1]), 100, 18), raw: () => null },
      ], { onRow: (r) => pick(r) }), "tall")),
      d.proxies.length ? section(t("Fundos cotados que seguem futuros de carbono", "Listed funds tracking carbon futures"), scroll(table<Proxy>(d.proxies, [
        { key: "symbol", label: "Ticker" }, { key: "name", label: t("Nome", "Name") },
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => `${n(x, 2)} ${r.currency}` },
        { key: "d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 2) }, { key: "m_pct", label: "1M %", num: true, fmt: (x) => signed(x, 1) },
        { key: "y_pct", label: "12M %", num: true, fmt: (x) => signed(x, 1) },
      ], { onRow: (r) => v.run(`${r.symbol.replace(".L", " LN")} GP`) }))) : null,
      notes(d, t("Preços e conversões do ICAP Allowance Price Explorer, atualizado a cada poucos meses: veja a data de cada linha. Variação em moeda local, calculada aqui",
        "Prices and conversions from ICAP's Allowance Price Explorer, updated every few months: check each row's date. Change in local currency, computed here")));
    if (d.rows.length) pick(d.rows[0]);
    status(v, d, 7 * 24 * 60, t("preços de permissões de emissão", "emission allowance prices"));
    v.setExport(() => ({ name: "mercados_carbono", header: ["system", "date", "price", "currency", "usd", "eur", "y_pct"],
      rows: d.rows.map((r) => [r.name, r.date, r.price, r.currency, r.usd, r.eur, r.y_pct]) }));
  });
}

interface Cell { name: string; projects: number; issued: number; retired: number; remaining: number }
interface Project { id: string; name: string; registry: string; scope: string; type: string; country: string; status: string; issued: number; retired: number; remaining: number }
interface Token { symbol: string; name: string; price: number; date: string | null; volume_usd: number | null; d_pct: number | null }
interface Voluntary extends Prov { version: string | null; projects: number; registry: Cell[]; scope: Cell[]; country: Cell[]; issued_by_year: Record<string, number>;
  retired_by_year: Record<string, number>; top: Project[]; brazil: Project[]; brazil_total: number; tokens: Token[] }

const mt = (x: number) => n(x / 1e6, 1);

export async function voluntaryTab(v: View) {
  await page<Voluntary>(v, "Berkeley VROD", "/api/carx/voluntary", (d) => {
    const years = Object.keys({ ...d.issued_by_year, ...d.retired_by_year }).sort();
    const cells = (title: string, rows: Cell[]) => section(title, scroll(table<Cell>(rows, [
      { key: "name", label: title },
      { key: "projects", label: t("Projetos", "Projects"), num: true, fmt: (x) => n(x, 0) },
      { key: "issued", label: t("Emitidos (mi)", "Issued (M)"), num: true, fmt: mt },
      { key: "retired", label: t("Aposentados (mi)", "Retired (M)"), num: true, fmt: mt },
      { key: "remaining", label: t("Em estoque (mi)", "Remaining (M)"), num: true, fmt: mt },
    ]), "tall"));
    const projects = (rows: Project[]) => scroll(table<Project>(rows, [
      { key: "id", label: "ID" }, { key: "name", label: t("Projeto", "Project"), title: (r) => r.name }, { key: "registry", label: t("Registro", "Registry") },
      { key: "type", label: t("Tipo", "Type") }, { key: "country", label: t("País", "Country") },
      { key: "issued", label: t("Emitidos (mi)", "Issued (M)"), num: true, fmt: mt },
      { key: "retired", label: t("Aposentados (mi)", "Retired (M)"), num: true, fmt: mt },
      { key: "remaining", label: t("Estoque (mi)", "Remaining (M)"), num: true, fmt: mt },
      { key: "status", label: t("Situação", "Status") },
    ], { fit: true }), "tall");
    wrap(v,
      stats(stat(t("Projetos", "Projects"), n(d.projects, 0), d.version ? `VROD ${d.version}` : null), stat(t("No Brasil", "In Brazil"), n(d.brazil_total, 0)),
        ...d.tokens.map((k) => stat(`${k.symbol} (${k.date ?? "—"})`, `US$ ${n(k.price, 2)}`, t("crédito tokenizado", "tokenised credit"), k.name))),
      section(t("Créditos emitidos e aposentados por ano (mi tCO2e)", "Credits issued and retired by year (M tCO2e)"),
        chart({ labels: years, digits: 0, height: 230, lines: [
          { name: t("emitidos", "issued"), color: COLORS[0], values: years.map((y) => (d.issued_by_year[y] == null ? null : d.issued_by_year[y] / 1e6)) },
          { name: t("aposentados", "retired"), color: COLORS[1], values: years.map((y) => (d.retired_by_year[y] == null ? null : d.retired_by_year[y] / 1e6)) }] })),
      el("div", { class: "nrg-two" }, cells(t("Registro", "Registry"), d.registry), cells(t("Setor", "Scope"), d.scope)),
      cells(t("País do projeto", "Project country"), d.country),
      section(t("Maiores projetos do mundo", "Largest projects in the world"), projects(d.top)),
      section(t("Projetos no Brasil", "Projects in Brazil"), projects(d.brazil)),
      notes(d, t("Base de registros voluntários da UC Berkeley (Verra, Gold Standard, ACR, CAR). Não há preço gratuito por projeto: os créditos são negociados fora de bolsa. Totais calculados aqui",
        "UC Berkeley's Voluntary Registry Offsets Database (Verra, Gold Standard, ACR, CAR). There is no free price by project: credits trade over the counter. Totals computed here")));
    status(v, d, 45 * 24 * 60, t("registros do mercado voluntário", "voluntary market registries"));
    v.setExport(() => ({ name: "mercado_voluntario_brasil", header: ["id", "name", "registry", "type", "issued", "retired", "remaining", "status"],
      rows: d.brazil.map((p) => [p.id, p.name, p.registry, p.type, p.issued, p.retired, p.remaining, p.status]) }));
  });
}
