// ELXN tabs added in 2026-12: hourly prices by grid operator (ISO), volatility (VOLT), power flows (FLSW), ICE
// markets (ICE), and the unavailable-capacity and cost-calculator sections. Registers no function (elxn.ts does).
// Worker: powermarket.py /api/elxn/iso|vol|lcoecalc; powerflows.py /api/flsw/br|us|eu and /api/elxn/avail.
import "./elxntabs.css";
import { api, qs } from "../api";
import { t } from "../format";
import type { View } from "../types";
import { el, fill, sparkline, table } from "../ui";
import {
  align, chart, COLORS, n, notes, page, scroll, section, signed, stat, stats, status, wrap, type Prov,
} from "./energykit";

interface Named { name_pt: string; name_en: string }
const name = (r: Named) => t(r.name_pt, r.name_en);
const nameCol = (label: string) => ({ key: "name", label, fmt: (_: unknown, r: Named) => name(r), raw: (r: Named) => name(r) });
const calc = (x: number | null | undefined, digits = 1) => el("span", { class: "nrg-calc" }, n(x, digits));

/** A segmented row of choices; `pick` receives the chosen id. */
function chooser(options: [string, string][], active: string, pick: (id: string) => void): HTMLElement {
  return el("div", { class: "seg", role: "group" }, ...options.map(([id, label]) =>
    el("button", { type: "button", class: id === active ? "on" : "", "aria-pressed": String(id === active), onclick: () => pick(id) }, label)));
}

// ------------------------------------------------------------------ hourly day-ahead prices by operator

interface Hub extends Named { id: string; hours: (number | null)[]; avg: number | null; peak: number | null; off_peak: number | null;
  min: number | null; max: number | null; min_hour: number | null; max_hour: number | null }
interface Group { op: string; source: string; url: string; tz: string; unit: string; hubs: Hub[]; error: string | null }
interface Iso extends Prov { day: string; groups: Group[] }

const OPS: [string, string][] = [["ALL", "Todos / All"], ["CAISO", "CAISO"], ["MISO", "MISO"], ["ISONE", "ISO-NE"], ["NYISO", "NYISO"], ["PJM", "PJM"], ["EU", "Europa"], ["BR", "Brasil"]];
const HOURS = Array.from({ length: 24 }, (_, i) => String(i + 1));

export async function isoTab(v: View) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const op = OPS.find(([id]) => id !== "ALL" && words.includes(id))?.[0] ?? "ALL";
  const day = words.find((x) => /^\d{4}-\d{2}-\d{2}$/.test(x)) ?? "";
  const go = (nextOp: string, nextDay: string) => v.retail(["ISO", ...(nextOp === "ALL" ? [] : [nextOp]), ...(nextDay ? [nextDay] : [])]);
  await page<Iso>(v, "CAISO · MISO · ISO-NE · CCEE", `/api/elxn/iso?${qs({ op, day })}`, (d) => {
    const field = el("input", { class: "field sm", type: "date", value: d.day, "aria-label": t("Dia de entrega", "Delivery day") }) as HTMLInputElement;
    field.addEventListener("change", () => go(op, field.value));
    wrap(v,
      el("div", { class: "nrg-conv" }, chooser(OPS.map(([id, label]) => [id, id === "ALL" ? t("Todos", "All") : label]), op, (id) => go(id, day)),
        el("label", {}, t("Entrega", "Delivery"), field)),
      ...d.groups.map((g) => section(`${g.op} — ${g.unit} · ${g.tz}`,
        g.hubs.length ? scroll(table<Hub>(g.hubs, [
          nameCol("Hub") as any,
          { key: "avg", label: t("Média", "Average"), num: true, fmt: (x) => calc(x, 2) },
          { key: "peak", label: t("Ponta", "On-peak"), num: true, fmt: (x) => calc(x, 2) },
          { key: "off_peak", label: t("Fora de ponta", "Off-peak"), num: true, fmt: (x) => calc(x, 2) },
          { key: "min", label: t("Mín.", "Low"), num: true, fmt: (x, r) => (x == null ? "—" : `${n(x, 2)} (${r.min_hour}h)`) },
          { key: "max", label: t("Máx.", "High"), num: true, fmt: (x, r) => (x == null ? "—" : `${n(x, 2)} (${r.max_hour}h)`) },
          { key: "hours", label: t("24 horas", "24 hours"), fmt: (_, r) => sparkline(r.hours.filter((x): x is number => x != null), 120, 18), raw: () => null },
        ])) : el("div", { class: "empty" }, g.error ?? t("Sem preços.", "No prices.")),
        g.hubs.length ? chart({ labels: HOURS, height: 180, lines: g.hubs.slice(0, 6).map((h, i) => ({ name: name(h), color: COLORS[i % COLORS.length], values: h.hours })) }) : null,
        el("div", { class: "nrg-note" }, el("a", { href: g.url, target: "_blank", rel: "noreferrer noopener" }, g.source)))),
      notes(d, t("Preço do dia seguinte por hora (hora terminando em 1 a 24, no fuso de cada operador). Ponta: horas 7 a 22. Médias calculadas aqui. ERCOT e SPP não têm acesso público sem cadastro",
        "Day-ahead price by hour (hour ending 1 to 24, in each operator's time). On-peak: hours 7 to 22. Averages computed here. ERCOT and SPP have no public access without registration")));
    status(v, d, 24 * 60, t("preços horários do dia seguinte", "hourly day-ahead prices"));
    v.setExport(() => ({ name: `precos_horarios_${d.day}`, header: ["operator", "hub", ...HOURS],
      rows: d.groups.flatMap((g) => g.hubs.map((h) => [g.op, h.id, ...h.hours])) }));
  });
}

// ------------------------------------------------------------------ volatility

interface Vol extends Named { id: string; group: "power" | "fuel"; unit: string; last: number; date: string; days_per_year: number; vol30: number | null;
  vol90: number | null; vol250: number | null; percentile: number | null; max_move: number | null; max_move_date: string | null; n: number; points: [string, number][] }

export async function volTab(v: View) {
  await page<{ rows: Vol[] } & Prov>(v, "EIA · CCEE", "/api/elxn/vol", (d) => {
    const host = el("div", {});
    const pick = (r: Vol) => fill(host, section(`${name(r)} — ${t("volatilidade móvel de 30 observações (% ao ano)", "30-observation rolling volatility (% a year)")}`,
      chart({ labels: r.points.map((p) => p[0]), digits: 0, lines: [{ name: name(r), color: COLORS[0], values: r.points.map((p) => p[1]) }] })));
    wrap(v,
      host,
      scroll(table<Vol>(d.rows, [
        nameCol(t("Série", "Series")) as any,
        { key: "last", label: t("Último", "Last"), num: true, fmt: (x, r) => `${n(x, 2)} ${r.unit}` },
        { key: "vol30", label: "Vol 30", num: true, fmt: (x) => calc(x) },
        { key: "vol90", label: "Vol 90", num: true, fmt: (x) => calc(x) },
        { key: "vol250", label: "Vol 250", num: true, fmt: (x) => calc(x) },
        { key: "percentile", label: t("Percentil", "Percentile"), num: true, fmt: (x) => calc(x, 0) },
        { key: "max_move", label: t("Maior variação %", "Largest move %"), num: true, fmt: (x) => signed(x, 1) },
        { key: "max_move_date", label: t("Quando", "When") },
        { key: "points", label: t("Tendência", "Trend"), fmt: (_, r) => sparkline(r.points.slice(-120).map((p) => p[1]), 90, 18), raw: () => null },
        { key: "date", label: t("Até", "Through") },
      ], { onRow: (r) => pick(r) })),
      notes(d, t("Desvio-padrão dos retornos logarítmicos diários, anualizado (252 pregões; 365 dias onde o preço sai todo dia). Retornos com preço zero ou negativo ficam de fora. Percentil: posição da vol 30 atual no próprio histórico",
        "Standard deviation of daily log returns, annualised (252 sessions; 365 days where a price is published daily). Returns with a zero or negative price are left out. Percentile: where today's 30 vol sits in its own history")));
    if (d.rows.length) pick(d.rows[0]);
    status(v, d, 24 * 60, t("volatilidade calculada", "computed volatility"));
    v.setExport(() => ({ name: "volatilidade_energia", header: ["id", "date", "last", "unit", "vol30", "vol90", "vol250", "percentile", "max_move_pct"],
      rows: d.rows.map((r) => [r.id, r.date, r.last, r.unit, r.vol30, r.vol90, r.vol250, r.percentile, r.max_move]) }));
  });
}

// ------------------------------------------------------------------ power flows

interface Link { id: string; from: string; to: string; date: string; last: number; avg7: number | null; avg30: number | null; points: [string, number][] }
interface Area { id: string; name: string; date: string; demand: number | null; generation: number | null; interchange: number | null; points: [string, number][] }
interface Partner { name: string; date: string; last: number; avg7: number | null; avg30: number | null; now: number | null; points: [string, number][] }

const trend = { key: "points", label: "90d", fmt: (_: unknown, r: { points: [string, number][] }) => sparkline(r.points.map((p) => p[1]), 100, 18), raw: () => null };

async function brFlows(v: View, controls: HTMLElement) {
  await page<{ links: Link[] } & Prov>(v, "ONS", "/api/flsw/br", (d) => {
    const a = align(d.links.map((l) => l.points));
    wrap(v, controls,
      scroll(table<Link>(d.links, [
        { key: "from", label: t("De", "From") }, { key: "to", label: t("Para", "To") },
        { key: "last", label: "MW", num: true, fmt: (x) => signed(x, 0) },
        { key: "avg7", label: t("Média 7d", "7d average"), num: true, fmt: (x) => signed(x, 0) },
        { key: "avg30", label: t("Média 30d", "30d average"), num: true, fmt: (x) => signed(x, 0) },
        trend as any, { key: "date", label: t("Até", "Through") },
      ])),
      chart({ labels: a.labels, digits: 0, height: 240, lines: d.links.map((l, i) => ({ name: `${l.from} → ${l.to}`, color: COLORS[i % COLORS.length], values: a.values[i] })) }),
      notes(d, t("Intercâmbio entre subsistemas, MW médios do dia. Positivo: do primeiro para o segundo", "Interchange between subsystems, average MW of the day. Positive: from the first to the second")));
    status(v, d, 24 * 60, t("intercâmbio do ONS", "ONS interchange"));
    v.setExport(() => ({ name: "intercambio_br", header: ["date", ...d.links.map((l) => l.id)], rows: a.labels.map((day, i) => [day, ...a.values.map((s) => s[i])]) }));
  });
}

async function usFlows(v: View, controls: HTMLElement) {
  await page<{ rows: Area[] } & Prov>(v, "EIA-930", "/api/flsw/us", (d) => {
    wrap(v, controls,
      scroll(table<Area>(d.rows, [
        { key: "name", label: t("Área de controle", "Balancing authority") },
        { key: "demand", label: t("Demanda MW", "Demand MW"), num: true, fmt: (x) => n(x, 0) },
        { key: "generation", label: t("Geração MW", "Generation MW"), num: true, fmt: (x) => n(x, 0) },
        { key: "interchange", label: t("Exportação líquida MW", "Net export MW"), num: true, fmt: (x) => signed(x, 0) },
        trend as any, { key: "date", label: t("Até", "Through") },
      ]), "tall"),
      notes(d, t("Médias de 7 dias. Intercâmbio positivo: a área exporta", "7-day averages. Positive interchange: the area exports")));
    status(v, d, 3 * 24 * 60, t("operação das áreas de controle (EIA-930)", "balancing authority operations (EIA-930)"));
    v.setExport(() => ({ name: "eia930", header: ["id", "name", "date", "demand_mw", "generation_mw", "net_export_mw"],
      rows: d.rows.map((r) => [r.id, r.name, r.date, r.demand, r.generation, r.interchange]) }));
  });
}

async function euFlows(v: View, controls: HTMLElement, country: string) {
  await page<{ country: string; countries: (Named & { id: string })[]; rows: Partner[]; net_avg7: number | null } & Prov>(v, "energy-charts", `/api/flsw/eu?${qs({ c: country })}`, (d) => {
    const select = el("select", { class: "field", "aria-label": t("País", "Country"), onchange: () => v.retail(["FLOWS", "EU", (select as HTMLSelectElement).value]) },
      ...d.countries.map((c) => el("option", { value: c.id, selected: c.id === d.country }, name(c))));
    const a = align(d.rows.map((r) => r.points));
    wrap(v, controls,
      el("div", { class: "nrg-conv" }, el("label", {}, t("País", "Country"), select)),
      stats(stat(t("Saldo médio 7d (GW)", "7d average net (GW)"), signed(d.net_avg7, 2), t("positivo: importa", "positive: imports"))),
      scroll(table<Partner>(d.rows, [
        { key: "name", label: t("Parceiro", "Partner") },
        { key: "avg7", label: t("Média 7d GW", "7d average GW"), num: true, fmt: (x) => signed(x, 2) },
        { key: "avg30", label: t("Média 30d GW", "30d average GW"), num: true, fmt: (x) => signed(x, 2) },
        { key: "now", label: t("Agora GW", "Now GW"), num: true, fmt: (x) => signed(x, 2) },
        trend as any,
      ])),
      chart({ labels: a.labels, height: 240, lines: d.rows.slice(0, 6).map((r, i) => ({ name: r.name, color: COLORS[i % COLORS.length], values: a.values[i] })) }),
      notes(d, t("Fluxo físico transfronteiriço; positivo quando o país importa do parceiro", "Physical cross-border flow; positive when the country imports from the partner")));
    status(v, d, 24 * 60, t("fluxos físicos (ENTSO-E via energy-charts)", "physical flows (ENTSO-E via energy-charts)"));
    v.setExport(() => ({ name: `fluxos_${d.country}`, header: ["date", ...d.rows.map((r) => r.name)], rows: a.labels.map((day, i) => [day, ...a.values.map((s) => s[i])]) }));
  });
}

export async function flowsTab(v: View) {
  const words = v.ctx.tails.map((x) => x.toUpperCase());
  const area = words.includes("EU") ? "EU" : words.includes("US") || words.includes("EUA") ? "US" : "BR";
  const controls = el("div", { class: "nrg-conv" }, chooser([["BR", t("Brasil", "Brazil")], ["US", t("EUA", "US")], ["EU", t("Europa", "Europe")]], area,
    (id) => v.retail(["FLOWS", id])));
  if (area === "US") return usFlows(v, controls);
  if (area === "EU") return euFlows(v, controls, words.find((x) => x.length === 2 && x !== "EU" && x !== "US" && x !== "BR") ?? "DE");
  return brFlows(v, controls);
}

// ------------------------------------------------------------------ ICE

interface Product { id: string; pt: string; en: string; cls: string; exchange: string | null; type: string; unit: string | null; last: number | null;
  chg: number | null; pct: number | null; date: string | null; contract: string | null; active: boolean }
interface IceHub extends Named { id: string; date: string; last: number; d_pct?: number | null; w_pct?: number | null; mwh?: number | null; points: [string, number][] }

export async function iceTab(v: View) {
  await page<{ items: Product[]; source: string; ingested_at: string; errors?: string[] }>(v, "ICE", "/api/comm/products", (d) => {
    const items = d.items.filter((x) => String(x.exchange ?? "").startsWith("ICE") && x.type !== "SPREAD" && x.last != null);
    const hubs = el("div", {}, el("div", { class: "nrg-note" }, t("Carregando hubs elétricos…", "Loading power hubs…")));
    wrap(v,
      section(t("Futuros da ICE (contrato à vista, com atraso)", "ICE futures (front contract, delayed)"),
        scroll(table<Product>(items, [
          { key: "name", label: t("Produto", "Product"), fmt: (_, r) => t(r.pt, r.en), raw: (r) => t(r.pt, r.en) },
          { key: "contract", label: t("Contrato", "Contract") },
          { key: "last", label: t("Último", "Last"), num: true, fmt: (x) => n(x, 2) },
          { key: "pct", label: "1D %", num: true, fmt: (x) => signed(x, 2) },
          { key: "unit", label: t("Unidade", "Unit") },
          { key: "date", label: t("Data", "Date") },
        ], { onRow: (r) => v.run(`CCRV ${r.id}`) }), "tall")),
      hubs,
      el("div", { class: "nrg-notes" },
        el("span", { class: "covchip" }, t("Clique numa linha para abrir a curva (CCRV). Páginas públicas da ICE e Yahoo: uso pessoal, sem redistribuição; dados de bolsa em tempo real são pagos",
          "Click a row to open its curve (CCRV). ICE public pages and Yahoo: personal use, no redistribution; real-time exchange data is paid")),
        ...(d.errors ?? []).map((e) => el("span", { class: "covchip err-chip" }, String(e)))));
    v.status({ source: d.source, ingested: d.ingested_at, base: t("futuros da ICE", "ICE futures") });
    v.setExport(() => ({ name: "ice_futuros", header: ["root", "name", "contract", "last", "pct", "unit", "date"],
      rows: items.map((r) => [r.id, t(r.pt, r.en), r.contract, r.last, r.pct, r.unit, r.date]) }));
    void api<{ rows: IceHub[] }>("/api/elxn/us", { signal: v.signal, timeoutMs: 180_000 }).then((h) => {
      if (v.signal.aborted) return;
      fill(hubs, section(t("Hubs elétricos da ICE (média dos negócios de ponta, EIA)", "ICE power hubs (peak trade average, EIA)"),
        scroll(table<IceHub>(h.rows, [
          nameCol("Hub") as any,
          { key: "last", label: "US$/MWh", num: true, fmt: (x) => n(x, 2) },
          { key: "d_pct", label: "1D %", num: true, fmt: (x) => signed(x, 1) },
          { key: "w_pct", label: "1S %", num: true, fmt: (x) => signed(x, 1) },
          { key: "mwh", label: "MWh", num: true, fmt: (x) => n(x, 0) },
          { key: "points", label: t("Tendência", "Trend"), fmt: (_, r) => sparkline(r.points.slice(-60).map((p) => p[1]), 90, 18), raw: () => null },
          { key: "date", label: t("Entrega", "Delivery") },
        ]))));
    }, (e: Error) => {
      if (!v.signal.aborted) fill(hubs, el("div", { class: "nrg-note" }, `EIA · ICE: ${e.message}`));
    });
  });
}

// ------------------------------------------------------------------ unavailable capacity (ONS), appended to the outages tab

interface Avail extends Prov { date: string; installed: number; unavailable: number; share: number | null; n_plants: number;
  fuels: { fuel: string; installed: number; unavailable: number; share: number | null }[];
  plants: { plant: string; state: string; sub: string; fuel: string; installed: number; available: number; unavailable: number }[];
  days: [string, number, number][] }

export async function availSection(v: View, host: HTMLElement) {
  fill(host, el("div", { class: "nrg-note" }, t("Carregando disponibilidade das usinas (ONS)…", "Loading plant availability (ONS)…")));
  try {
    const d = await api<Avail>("/api/elxn/avail", { signal: v.signal, timeoutMs: 240_000 });
    if (v.signal.aborted) return;
    fill(host, section(`${t("Brasil: capacidade indisponível por usina (ONS)", "Brazil: unavailable capacity by plant (ONS)")} — ${d.date}`,
      stats(stat(t("Instalada", "Installed"), `${n(d.installed / 1000, 1)} GW`), stat(t("Indisponível", "Unavailable"), calc(d.unavailable / 1000, 1), "GW"),
        stat("%", calc(d.share, 1)), stat(t("Usinas", "Plants"), n(d.n_plants, 0))),
      chart({ labels: d.days.map((x) => x[0]), digits: 1, lines: [{ name: t("disponível (GW)", "available (GW)"), color: COLORS[0], values: d.days.map((x) => x[2]) }] }),
      el("div", { class: "nrg-two" },
        scroll(table(d.fuels, [
          { key: "fuel", label: t("Fonte", "Fuel") },
          { key: "installed", label: t("Instalada MW", "Installed MW"), num: true, fmt: (x: number) => n(x, 0) },
          { key: "unavailable", label: t("Indisp. MW", "Unavail. MW"), num: true, fmt: (x: number) => calc(x, 0) },
          { key: "share", label: "%", num: true, fmt: (x: number | null) => calc(x, 1) },
        ])),
        scroll(table(d.plants, [
          { key: "plant", label: t("Usina", "Plant") }, { key: "state", label: "UF" }, { key: "fuel", label: t("Fonte", "Fuel") },
          { key: "unavailable", label: t("Indisp. MW", "Unavail. MW"), num: true, fmt: (x: number) => calc(x, 0) },
          { key: "installed", label: t("Instalada MW", "Installed MW"), num: true, fmt: (x: number) => n(x, 0) },
        ]), "tall")),
      el("div", { class: "nrg-note" }, t("Indisponível = instalada − disponibilidade operacional do ONS (manutenção, falha forçada e, nas hidrelétricas, perda de queda). Não é aviso de parada e não traz a causa.",
        "Unavailable = installed − ONS operational availability (maintenance, forced outages and, for hydro, lost head). It is not an outage notice and carries no cause."))));
  } catch (e) {
    if (!v.signal.aborted) fill(host, el("div", { class: "nrg-note" }, `ONS: ${(e as Error).message}`));
  }
}

// ------------------------------------------------------------------ generation cost calculator, appended to the LCOE tab

interface CalcRow extends Named { id: string; capex: number; fom: number; vom: number; hr: number; cf: number; cf_assumed: boolean; capital: number;
  fixed: number; variable: number; fuel: number; carbon: number; lcoe: number }
interface Calc extends Prov { rows: CalcRow[]; wacc: number; life: number; gas: number; coal: number; co2: number; tech: string | null; gas_date: string | null; dollars: number }

export async function lcoeCalc(v: View, host: HTMLElement) {
  const values: Record<string, string> = {};
  const load = async () => {
    try {
      const d = await api<Calc>(`/api/elxn/lcoecalc?${qs(values)}`, { signal: v.signal, timeoutMs: 120_000 });
      if (!v.signal.aborted) paint(d);
    } catch (e) {
      if (!v.signal.aborted) fill(host, el("div", { class: "nrg-note" }, (e as Error).message));
    }
  };
  const input = (key: string, label: string, shown: number | string, step: string) => {
    const field = el("input", { class: "field sm", type: "number", step, value: values[key] ?? String(shown), "aria-label": label }) as HTMLInputElement;
    field.addEventListener("change", () => { values[key] = field.value; void load(); });
    return el("label", {}, label, field);
  };
  const paint = (d: Calc) => {
    const chosen = d.rows.find((r) => r.id === d.tech);
    const select = el("select", { class: "field", "aria-label": t("Tecnologia editada", "Technology edited"), onchange: () => {
      for (const k of ["capex", "fom", "vom", "hr", "cf"]) delete values[k];
      values.tech = (select as HTMLSelectElement).value;
      void load();
    } }, el("option", { value: "" }, t("— nenhuma —", "— none —")), ...d.rows.map((r) => el("option", { value: r.id, selected: r.id === d.tech }, name(r))));
    fill(host, section(t(`Calculadora de custo nivelado (US$/MWh, dólares de ${d.dollars})`, `Levelised cost calculator (US$/MWh, ${d.dollars} dollars)`),
      el("div", { class: "nrg-conv elx-form" },
        input("wacc", "WACC %", d.wacc, "0.5"), input("life", t("Anos", "Years"), d.life, "1"),
        input("gas", `${t("Gás", "Gas")} US$/MMBtu`, d.gas, "0.1"), input("coal", `${t("Carvão", "Coal")} US$/MMBtu`, d.coal, "0.1"),
        input("co2", `${t("Carbono", "Carbon")} US$/tCO2`, d.co2, "5")),
      el("div", { class: "nrg-conv elx-form" }, el("label", {}, t("Editar tecnologia", "Edit technology"), select),
        ...(chosen ? [input("capex", "CAPEX US$/kW", chosen.capex, "10"), input("fom", "O&M fixo US$/kW·ano", chosen.fom, "1"),
          input("vom", "O&M var. US$/MWh", chosen.vom, "0.1"), input("hr", "Heat rate MMBtu/MWh", chosen.hr, "0.1"),
          input("cf", t("Fator de capacidade %", "Capacity factor %"), chosen.cf, "1")] : [])),
      scroll(table<CalcRow>(d.rows, [
        nameCol(t("Tecnologia", "Technology")) as any,
        { key: "lcoe", label: "LCOE", num: true, fmt: (x) => calc(x, 1) },
        { key: "capital", label: t("Capital", "Capital"), num: true, fmt: (x) => calc(x, 1) },
        { key: "fixed", label: t("O&M fixo", "Fixed O&M"), num: true, fmt: (x) => calc(x, 1) },
        { key: "variable", label: t("O&M var.", "Var. O&M"), num: true, fmt: (x) => calc(x, 1) },
        { key: "fuel", label: t("Combustível", "Fuel"), num: true, fmt: (x) => calc(x, 1) },
        { key: "carbon", label: t("Carbono", "Carbon"), num: true, fmt: (x) => calc(x, 1) },
        { key: "capex", label: "CAPEX", num: true, fmt: (x) => n(x, 0) },
        { key: "cf", label: "FC %", num: true, fmt: (x, r) => `${n(x, 0)}${r.cf_assumed ? " *" : ""}` },
      ])),
      el("div", { class: "nrg-note" }, t(`Custos: NREL ATB 2025 (cenário moderado, sem crédito fiscal). Gás: último Henry Hub${d.gas_date ? ` (${d.gas_date})` : ""}. * fator de capacidade assumido aqui, edite.`,
        `Costs: NREL ATB 2025 (moderate scenario, no tax credit). Gas: latest Henry Hub${d.gas_date ? ` (${d.gas_date})` : ""}. * capacity factor assumed here, edit it.`))));
  };
  await load();
}
