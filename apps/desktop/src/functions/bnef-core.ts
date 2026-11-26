// BNEF without the DOM: page table and command tails, chart scales, and the calculators of BNEF Tools. Every calculator
// works on the user's own inputs (null = blank) and answers null when one it needs is missing or impossible.
// Tests: tests/bnef.test.ts.

// ------------------------------------------------------------------ pages

export interface Sub { id: string; pt: string; en: string }
export interface Page { id: string; pt: string; en: string; tail: string; subs: Sub[]; /** Research sector shown under "Research" of the page. */ sector?: string }

export const PAGES: Page[] = [
  { id: "home", pt: "BNEF: Início", en: "BNEF: Home", tail: "", subs: [] },
  { id: "data", pt: "Dados BNEF", en: "BNEF Data", tail: "DATA", subs: [
    { id: "all", pt: "Todas as séries", en: "All series" }, { id: "power", pt: "Eletricidade", en: "Electricity" }, { id: "capacity", pt: "Capacidade", en: "Capacity" },
    { id: "costs", pt: "Custos", en: "Costs" }, { id: "energy", pt: "Energia", en: "Energy" }, { id: "emissions", pt: "Emissões e carbono", en: "Emissions and carbon" },
    { id: "transport", pt: "Veículos elétricos", en: "Electric vehicles" }, { id: "minerals", pt: "Minerais", en: "Minerals" },
    { id: "live", pt: "Mensal, diário e horário", en: "Monthly, daily and hourly" }, { id: "markets", pt: "Séries de mercado", en: "Market series" }] },
  { id: "tools", pt: "Ferramentas BNEF", en: "BNEF Tools", tail: "TOOLS", subs: [
    { id: "lcoe", pt: "Calculadora de LCOE", en: "LCOE calculator" }, { id: "storage", pt: "Arbitragem com bateria (PLD)", en: "Storage arbitrage (PLD)" },
    { id: "tco", pt: "Custo total do carro elétrico (TCO)", en: "EV total cost of ownership" }, { id: "emissions", pt: "Conversor de emissões", en: "Emissions converter" },
    { id: "carbon", pt: "Custo de carbono por MWh", en: "Carbon cost per MWh" }] },
  { id: "neo", pt: "New Energy Outlook", en: "New Energy Outlook", tail: "NEO", subs: [
    { id: "aeo", pt: "Longo prazo: EIA AEO (EUA)", en: "Long term: EIA AEO (US)" }, { id: "steo", pt: "Curto prazo: EIA STEO", en: "Short term: EIA STEO" },
    { id: "history", pt: "Histórico por fonte", en: "History by source" }, { id: "research", pt: "Pesquisa: perspectivas (outlook)", en: "Research: outlooks" }] },
  { id: "evo", pt: "Electric Vehicle Outlook", en: "Electric Vehicle Outlook", tail: "EVO", sector: "ev", subs: [
    { id: "countries", pt: "Países", en: "Countries" }, { id: "share", pt: "Parcela nas vendas", en: "Share of sales" }, { id: "sales", pt: "Vendas", en: "Sales" },
    { id: "stock", pt: "Frota", en: "Fleet" }, { id: "minerals", pt: "Minerais de bateria", en: "Battery minerals" }, { id: "research", pt: "Pesquisa", en: "Research" }] },
  { id: "transition", pt: "Transição energética", en: "Energy Transition", tail: "TRANSITION", sector: "carbon", subs: [
    { id: "score", pt: "Painel do país", en: "Country scorecard" }, { id: "mix", pt: "Geração mensal", en: "Monthly generation" }, { id: "carbon", pt: "Preço do carbono", en: "Carbon price" },
    { id: "europe", pt: "Preços de energia na Europa", en: "European power prices" }, { id: "investment", pt: "Investimento", en: "Investment" },
    { id: "research", pt: "Pesquisa", en: "Research" }] },
  { id: "grid", pt: "Redes e armazenamento", en: "Grid & Storage", tail: "GRID", sector: "grid", subs: [
    { id: "overview", pt: "Visão geral do SIN", en: "Brazilian grid overview" }, { id: "ear", pt: "Reservatórios (EAR)", en: "Reservoirs (EAR)" },
    { id: "cmo", pt: "Custo marginal (CMO)", en: "Marginal cost (CMO)" }, { id: "pld", pt: "PLD horário", en: "Hourly PLD" }, { id: "mix", pt: "Balanço por fonte", en: "Balance by source" },
    { id: "curtailment", pt: "Cortes de eólica e solar", en: "Wind and solar curtailment" }, { id: "pipeline", pt: "Projetos (ANEEL SIGA)", en: "Project pipeline (ANEEL SIGA)" },
    { id: "research", pt: "Pesquisa", en: "Research" }] },
  { id: "other", pt: "Outras ferramentas | USER", en: "Other Tools | USER", tail: "USER", subs: [] },
];
/** Pages without a place in the side menu. */
export const HIDDEN = { themes: "THEMES", research: "RESEARCH" } as const;

export interface Where { page: string; sub: string }

const first = (p: string) => PAGES.find((x) => x.id === p)?.subs[0]?.id ?? "";

/** "BNEF GRID PLD" → {page: "grid", sub: "pld"}; unknown words open the home page. */
export function fromTails(tails: string[]): Where {
  const [a = "", b = ""] = tails.map((x) => x.toUpperCase());
  if (a === "THEMES") return { page: "themes", sub: "" };
  if (a === "RESEARCH") return { page: "research", sub: "" };
  const p = PAGES.find((x) => x.tail && x.tail === a) ?? (a === "OTHER" ? PAGES[PAGES.length - 1] : undefined);
  if (!p) return { page: "home", sub: "" };
  return { page: p.id, sub: p.subs.find((s) => s.id.toUpperCase() === b)?.id ?? first(p.id) };
}

export function toTails(w: Where): string[] {
  if (w.page === "themes" || w.page === "research") return [HIDDEN[w.page]];
  const p = PAGES.find((x) => x.id === w.page);
  if (!p?.tail) return [];
  return w.sub && w.sub !== first(p.id) ? [p.tail, w.sub.toUpperCase()] : [p.tail];
}

export const firstSub = first;

// ------------------------------------------------------------------ research rows

/** Time column: "16:05" today, "24/11" this year, "24/11/25" before; a bare date never gets a clock time. "" unknown. */
export function rowTime(iso: string | null | undefined, now: Date, tz: string): string {
  if (!iso) return "—";
  const bare = /^\d{4}-\d{2}-\d{2}$/.test(iso);
  const d = new Date(bare ? `${iso}T12:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return "—";
  const zone = bare ? "UTC" : tz;
  const day = (x: Date, z: string) => new Intl.DateTimeFormat("en-CA", { timeZone: z, year: "numeric", month: "2-digit", day: "2-digit" }).format(x);
  const own = day(d, zone), today = day(now, tz);
  if (!bare && own === today) return new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
  const [y, m, dd] = own.split("-");
  return y === today.slice(0, 4) ? `${dd}/${m}` : `${dd}/${m}/${y.slice(2)}`;
}

export const fold = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

/** Every word of `q` starts a word of `text`. */
export function matches(text: string, q: string): boolean {
  const words = fold(q).match(/[a-z0-9]+/g) ?? [];
  const hay = ` ${(fold(text).match(/[a-z0-9]+/g) ?? []).join(" ")}`;
  return words.every((w) => hay.includes(` ${w}`));
}

// ------------------------------------------------------------------ chart scales

/** "Nice" ticks that cover [lo, hi] in about n steps. */
export function ticks(lo: number, hi: number, n = 5): number[] {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [];
  if (lo === hi) { const pad = Math.abs(lo) > 0 ? Math.abs(lo) * 0.1 : 1; lo -= pad; hi += pad; }
  const raw = (hi - lo) / Math.max(1, n);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw * 0.999)!;
  const out: number[] = [];
  for (let i = Math.floor(lo / step + 1e-9); i * step < hi + step * (1 - 1e-9); i++) out.push(Number((i * step).toPrecision(12)));
  return out;
}

/** Union of the dates of several lines, ascending. */
export const unionDates = (lines: { points: [string, number][] }[]) => [...new Set(lines.flatMap((l) => l.points.map((p) => p[0])))].sort();

/** Stacked bounds per line over the union of dates (missing = 0; negatives stack below zero). */
export function stack(lines: { points: [string, number][] }[], dates: string[]): { lo: number; hi: number }[][] {
  const pos = new Array(dates.length).fill(0), neg = new Array(dates.length).fill(0);
  return lines.map((l) => {
    const at = new Map(l.points);
    return dates.map((d, i) => {
      const x = at.get(d) ?? 0;
      if (x >= 0) { const lo = pos[i]; pos[i] += x; return { lo, hi: pos[i] }; }
      const hi = neg[i];
      neg[i] += x;
      return { lo: neg[i], hi };
    });
  });
}

// ------------------------------------------------------------------ tools

export type Num = number | null;
const ok = (...xs: Num[]): boolean => xs.every((x) => x !== null && Number.isFinite(x));

/** "1.234,5" / "1,234.5" / "1234.5" → number; blank or not a number → null. */
export function parseNum(s: string): Num {
  let x = s.trim().replace(/\s/g, "");
  if (!x) return null;
  const c = x.lastIndexOf(","), p = x.lastIndexOf(".");
  if (c >= 0 && p >= 0) x = c > p ? x.replace(/\./g, "").replace(",", ".") : x.replace(/,/g, "");
  else if (c >= 0) x = x.replace(",", ".");
  return /^[-+]?(\d+\.?\d*|\.\d+)$/.test(x) ? Number(x) : null;
}

/** Capital recovery factor: the yearly payment per unit of capital over `years` at `rate` (0.08 = 8 %). */
export function crf(rate: number, years: number): number | null {
  if (!(years > 0) || !(rate > -1)) return null;
  return rate === 0 ? 1 / years : (rate * (1 + rate) ** years) / ((1 + rate) ** years - 1);
}

export interface LcoeIn { capex: Num; fixed: Num; variable: Num; fuel: Num; eff: Num; cf: Num; wacc: Num; life: Num; degr: Num; co2: Num; co2f: Num }
export interface LcoeOut { lcoe: number; capital: number; fixed: number; variable: number; fuel: number; carbon: number; mwhYear: number; crf: number }

/** Levelised cost (US$/MWh). Inputs: capex US$/kW, fixed O&M US$/kW-yr, variable O&M US$/MWh, fuel US$/MMBtu, efficiency %, capacity
 *  factor %, WACC %, life in years, output loss % a year, carbon price US$/t, emission factor of the fuel kgCO2/GJ. Capex, capacity
 *  factor, WACC and life are required; the others count as zero when blank (fuel then needs an efficiency). The energy of year t is
 *  discounted like the money, so output loss raises capital and fixed O&M per MWh. */
export function lcoe(i: LcoeIn): LcoeOut | null {
  if (!ok(i.capex, i.cf, i.wacc, i.life)) return null;
  const life = Math.round(i.life!), r = i.wacc! / 100, cf = i.cf! / 100, d = (i.degr ?? 0) / 100;
  if (life < 1 || life > 100 || !(cf > 0 && cf <= 1) || !(r > -1) || i.capex! < 0 || d < 0 || d >= 1) return null;
  const heat = i.eff && i.eff > 0 && i.eff <= 100 ? 3.412142 / (i.eff / 100) : null; // MMBtu per MWh
  if ((i.fuel ?? 0) > 0 && heat === null) return null;
  if ((i.co2 ?? 0) > 0 && (i.co2f ?? 0) > 0 && heat === null) return null;
  let energy = 0, annuity = 0;
  for (let t = 1; t <= life; t++) {
    const df = (1 + r) ** -t;
    energy += 8.76 * cf * (1 - d) ** (t - 1) * df;
    annuity += df;
  }
  if (!(energy > 0)) return null;
  const capital = i.capex! / energy;
  const fixed = ((i.fixed ?? 0) * annuity) / energy;
  const variable = i.variable ?? 0;
  const fuel = (i.fuel ?? 0) * (heat ?? 0);
  const carbon = (i.co2 ?? 0) > 0 && (i.co2f ?? 0) > 0 ? (3.6 / (i.eff! / 100)) * (i.co2f! / 1000) * i.co2! : 0;
  return { lcoe: capital + fixed + variable + fuel + carbon, capital, fixed, variable, fuel, carbon, mwhYear: 8.76 * cf, crf: crf(r, life)! };
}

export interface ArbDay { day: string; profit: number; buy: Num; sell: Num; cycled: boolean }

/** One charge-discharge cycle a day on 24 hourly prices, with perfect foresight: the `hours` cheapest hours before hour k buy 1 MW,
 *  the `hours` dearest hours from k on sell 1 MW × efficiency, for the k that earns the most; `cost` is charged per MWh sold. A day
 *  with a missing hour is skipped (null); a day that loses money is not cycled. Per MW of charging power. */
export function arbitrageDay(prices: Num[], hours: number, eff: number, cost: number): { profit: number; buy: Num; sell: Num; cycled: boolean } | null {
  if (prices.length !== 24 || prices.some((x) => x === null || !Number.isFinite(x)) || hours < 1 || hours > 12 || !(eff > 0 && eff <= 1)) return null;
  const p = prices as number[];
  let best = { profit: 0, buy: null as Num, sell: null as Num, cycled: false };
  for (let k = hours; k <= 24 - hours; k++) {
    const buy = p.slice(0, k).sort((a, b) => a - b).slice(0, hours).reduce((s, x) => s + x, 0);
    const sell = p.slice(k).sort((a, b) => b - a).slice(0, hours).reduce((s, x) => s + x, 0);
    const profit = eff * (sell - cost * hours) - buy;
    if (profit > best.profit) best = { profit, buy: buy / hours, sell: sell / hours, cycled: true };
  }
  return best;
}

export interface ArbOut { days: ArbDay[]; skipped: number; total: number; perDay: number; cycled: number; buy: Num; sell: Num; annual: number }

export function arbitrage(days: Record<string, Record<string, Num[]>>, sub: string, hours: number, eff: number, cost: number): ArbOut | null {
  const out: ArbDay[] = [];
  let skipped = 0;
  for (const d of Object.keys(days).sort()) {
    const r = days[d][sub] ? arbitrageDay(days[d][sub], hours, eff, cost) : null;
    if (r) out.push({ day: d, ...r }); else skipped++;
  }
  if (!out.length) return null;
  const total = out.reduce((s, x) => s + x.profit, 0);
  const on = out.filter((x) => x.cycled);
  const avg = (k: "buy" | "sell") => (on.length ? on.reduce((s, x) => s + x[k]!, 0) / on.length : null);
  return { days: out, skipped, total, perDay: total / out.length, cycled: on.length, buy: avg("buy"), sell: avg("sell"), annual: (total / out.length) * 365 };
}

export interface TcoSide { price: Num; use: Num; energy: Num; upkeep: Num; resale: Num }
export interface TcoIn { km: Num; years: Num; rate: Num; ev: TcoSide; ice: TcoSide }
export interface TcoPart { total: number; perKm: number; purchase: number; energy: number; upkeep: number; resale: number }

/** Present cost of owning a car. use = kWh/100 km or l/100 km, energy = price per kWh or litre, upkeep = per year, resale = % of the
 *  price at the end. Price, use, energy, km and years are required; upkeep, resale and the discount rate count as zero when blank. */
export function tco(i: TcoIn, side: "ev" | "ice"): TcoPart | null {
  const s = i[side];
  if (!ok(s.price, s.use, s.energy, i.km, i.years) || i.km! <= 0) return null;
  const n = Math.round(i.years!), r = (i.rate ?? 0) / 100;
  if (n < 1 || n > 40 || r <= -1) return null;
  let a = 0;
  for (let t = 1; t <= n; t++) a += (1 + r) ** -t;
  const energy = (i.km! / 100) * s.use! * s.energy! * a;
  const upkeep = (s.upkeep ?? 0) * a;
  const resale = ((s.resale ?? 0) / 100) * s.price! * (1 + r) ** -n;
  const total = s.price! + energy + upkeep - resale;
  return { total, perKm: total / (i.km! * n), purchase: s.price!, energy, upkeep, resale };
}

/** First year from which the EV's present cost (without resale) is not above the other car's; null = not within 25 years. */
export function breakEven(i: TcoIn): number | null {
  for (let n = 1; n <= 25; n++) {
    const a = tco({ ...i, years: n }, "ev"), b = tco({ ...i, years: n }, "ice");
    if (!a || !b) return null;
    if (a.total + a.resale <= b.total + b.resale) return n;
  }
  return null;
}

/** Default CO2 factors of the 2006 IPCC Guidelines, vol. 2: table 2.2 (kgCO2 per GJ, lower heating value) and table 1.2 (GJ per tonne). */
export const FUELS: { id: string; pt: string; en: string; kg: number; gj: number }[] = [
  { id: "gas", pt: "Gás natural", en: "Natural gas", kg: 56.1, gj: 48.0 },
  { id: "coal", pt: "Carvão betuminoso", en: "Bituminous coal", kg: 94.6, gj: 25.8 },
  { id: "lignite", pt: "Linhito", en: "Lignite", kg: 101, gj: 11.9 },
  { id: "diesel", pt: "Óleo diesel", en: "Diesel oil", kg: 74.1, gj: 43.0 },
  { id: "gasoline", pt: "Gasolina", en: "Motor gasoline", kg: 69.3, gj: 44.3 },
  { id: "fueloil", pt: "Óleo combustível", en: "Residual fuel oil", kg: 77.4, gj: 40.4 },
  { id: "lpg", pt: "GLP", en: "LPG", kg: 63.1, gj: 47.3 },
  { id: "jet", pt: "Querosene de aviação", en: "Jet kerosene", kg: 71.5, gj: 44.1 },
  { id: "crude", pt: "Petróleo cru", en: "Crude oil", kg: 73.3, gj: 42.3 },
];
export const UNITS: { id: string; label: string; gj: number | null }[] = [
  { id: "t", label: "t", gj: null }, { id: "GJ", label: "GJ", gj: 1 }, { id: "MWh", label: "MWh", gj: 3.6 }, { id: "MMBtu", label: "MMBtu", gj: 1.055056 },
];

/** tCO2 from burning `qty` of a fuel. */
export function burn(fuel: string, qty: Num, unit: string): { gj: number; t: number } | null {
  const f = FUELS.find((x) => x.id === fuel), u = UNITS.find((x) => x.id === unit);
  if (!f || !u || !ok(qty)) return null;
  const gj = qty! * (u.gj ?? f.gj);
  return { gj, t: (gj * f.kg) / 1000 };
}

/** Carbon cost of one MWh of electricity: tCO2/MWh = 3.6 GJ ÷ efficiency × factor; cost = that × the carbon price. */
export function carbonCost(fuel: string, eff: Num, price: Num): { t: number; cost: number } | null {
  const f = FUELS.find((x) => x.id === fuel);
  if (!f || !ok(eff, price) || !(eff! > 0 && eff! <= 100)) return null;
  const t = ((3.6 / (eff! / 100)) * f.kg) / 1000;
  return { t, cost: t * price! };
}
