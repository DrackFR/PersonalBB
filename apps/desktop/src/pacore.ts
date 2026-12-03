// Pure pieces of the PORT analytics screens (TEV, ATTR, ATTD, POPT, SCEN grid): axis ticks, regrouping of security-level
// attribution into any classification, top/bottom lists and the rule-based attribution commentary. No DOM, so the
// node tests import it (tests/pacore.test.ts).

/** "Nice" axis ticks covering [lo, hi] with about n steps (1, 2, 2.5, 5 × 10^k). */
export function niceTicks(lo: number, hi: number, n = 5): number[] {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [0];
  if (lo === hi) { const d = Math.abs(lo) || 1; lo -= d / 2; hi += d / 2; }
  if (lo > hi) [lo, hi] = [hi, lo];
  const raw = (hi - lo) / Math.max(1, n);
  const p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? 10 * p;
  const a = Math.floor(lo / step + 1e-9) * step, b = Math.ceil(hi / step - 1e-9) * step;
  const out: number[] = [];
  for (let x = a; x <= b + step / 2; x += step) out.push(Math.abs(x) < step * 1e-9 ? 0 : +x.toPrecision(12));
  return out;
}

/** One security's period attribution (worker attribution.py "securities"). */
export interface SecAttr {
  ticker: string; sector: string; ccy?: string; asset_class?: string;
  wp: number; wb: number; active: number; ret: number;
  allocation: number | null; selection: number | null; currency: number; total: number | null;
  contrib_p: number; contrib_b: number;
}

export interface GroupAttr {
  id: string; n: number; wp: number; wb: number; active: number;
  allocation: number | null; selection: number | null; currency: number; total: number | null;
  contrib_p: number; contrib_b: number; active_contrib: number; members: string[];
}

/** Security effects summed by a classification: they add up to the same total as the securities (allocation_i and
 *  selection_i are defined per security, so any grouping of them is a valid split of the active return). */
export function regroup(secs: SecAttr[], key: (s: SecAttr) => string): GroupAttr[] {
  const m = new Map<string, GroupAttr>();
  for (const s of secs) {
    const k = key(s) || "—";
    let g = m.get(k);
    if (!g) {
      g = { id: k, n: 0, wp: 0, wb: 0, active: 0, allocation: 0, selection: 0, currency: 0, total: 0, contrib_p: 0, contrib_b: 0, active_contrib: 0, members: [] };
      m.set(k, g);
    }
    g.n += 1; g.wp += s.wp; g.wb += s.wb; g.active += s.active; g.currency += s.currency;
    g.contrib_p += s.contrib_p; g.contrib_b += s.contrib_b; g.active_contrib += s.contrib_p - s.contrib_b;
    g.allocation = g.allocation == null || s.allocation == null ? null : g.allocation + s.allocation;
    g.selection = g.selection == null || s.selection == null ? null : g.selection + s.selection;
    g.total = g.total == null || s.total == null ? null : g.total + s.total;
    g.members.push(s.ticker);
  }
  return [...m.values()].sort((a, b) => b.wp + b.wb - (a.wp + a.wb));
}

/** The n largest and n smallest by `f` (nulls left out); the two lists never share an item. */
export function topBottom<T>(xs: T[], f: (x: T) => number | null | undefined, n = 5): { top: T[]; bottom: T[] } {
  const ok = xs.filter((x) => { const v = f(x); return v != null && Number.isFinite(v); });
  const desc = [...ok].sort((a, b) => (f(b) as number) - (f(a) as number));
  const top = desc.slice(0, n).filter((x) => (f(x) as number) > 0);
  const bottom = desc.slice().reverse().filter((x) => !top.includes(x) && (f(x) as number) < 0).slice(0, n);
  return { top, bottom };
}

const pp = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x * 100).toFixed(2)}`;

/** Rule-based commentary on an attribution result (no model call): what drove the active return, in pt and en. */
export function attrNarrative(d: {
  port_ret: number; bench_ret: number | null; active: number | null; bench_name?: string;
  totals?: { allocation: number | null; selection: number | null; interaction: number | null; currency?: number | null } | null;
  rows?: { sector: string; allocation: number | null; selection: number | null; interaction: number | null; total: number | null }[];
  securities?: SecAttr[]; period?: string;
}, sectorName: (s: string) => string = (s) => s): { pt: string; en: string } {
  const b = d.bench_name ?? "Ibovespa";
  if (d.active == null || d.bench_ret == null) {
    return { pt: `A carteira rendeu ${pp(d.port_ret)}% no período; sem retorno do ${b} para comparar.`,
             en: `The portfolio returned ${pp(d.port_ret)}% over the period; no ${b} return to compare with.` };
  }
  const beat = d.active >= 0;
  const pt: string[] = [`A carteira ${beat ? "superou" : "ficou atrás d"}${beat ? " o" : "o"} ${b} em ${Math.abs(d.active * 100).toFixed(2)} p.p. (${pp(d.port_ret)}% contra ${pp(d.bench_ret)}%).`];
  const en: string[] = [`The portfolio ${beat ? "outperformed" : "underperformed"} the ${b} by ${Math.abs(d.active * 100).toFixed(2)} pp (${pp(d.port_ret)}% vs ${pp(d.bench_ret)}%).`];
  const tt = d.totals;
  if (tt && tt.allocation != null && tt.selection != null) {
    const sel = tt.selection + (tt.interaction ?? 0);
    const effs: [string, string, number][] = [["alocação setorial", "sector allocation", tt.allocation], ["seleção de ativos", "security selection", sel]];
    if (tt.currency) effs.push(["câmbio", "currency", tt.currency]);
    effs.sort((x, y) => Math.abs(y[2]) - Math.abs(x[2]));
    const [m0, m1] = effs;
    pt.push(`O principal efeito foi ${m0[0]} (${pp(m0[2])} p.p.), seguido de ${m1[0]} (${pp(m1[2])} p.p.).`);
    en.push(`The main driver was ${m0[1]} (${pp(m0[2])} pp), followed by ${m1[1]} (${pp(m1[2])} pp).`);
  }
  const rows = (d.rows ?? []).filter((r) => r.total != null);
  if (rows.length) {
    const best = rows.reduce((a, r) => ((r.total as number) > (a.total as number) ? r : a));
    const worst = rows.reduce((a, r) => ((r.total as number) < (a.total as number) ? r : a));
    if ((best.total as number) > 0) {
      pt.push(`Setor que mais somou: ${sectorName(best.sector)} (${pp(best.total as number)} p.p.).`);
      en.push(`Best sector: ${sectorName(best.sector)} (${pp(best.total as number)} pp).`);
    }
    if ((worst.total as number) < 0) {
      pt.push(`Setor que mais tirou: ${sectorName(worst.sector)} (${pp(worst.total as number)} p.p.).`);
      en.push(`Worst sector: ${sectorName(worst.sector)} (${pp(worst.total as number)} pp).`);
    }
  }
  const secs = (d.securities ?? []).filter((s) => s.selection != null && s.wp > 0);
  if (secs.length) {
    const { top, bottom } = topBottom(secs, (s) => s.selection, 2);
    if (top.length) {
      pt.push(`Na seleção, destaque para ${top.map((s) => `${s.ticker} (${pp(s.selection as number)})`).join(" e ")}.`);
      en.push(`In selection, ${top.map((s) => `${s.ticker} (${pp(s.selection as number)})`).join(" and ")} stood out.`);
    }
    if (bottom.length) {
      pt.push(`Pesaram contra ${bottom.map((s) => `${s.ticker} (${pp(s.selection as number)})`).join(" e ")}.`);
      en.push(`${bottom.map((s) => `${s.ticker} (${pp(s.selection as number)})`).join(" and ")} detracted.`);
    }
  }
  const missed = (d.securities ?? []).filter((s) => s.wp === 0 && (s.total ?? 0) < 0).sort((a, b) => (a.total as number) - (b.total as number))[0];
  if (missed && Math.abs(missed.total as number) > 0.001) {
    pt.push(`Não ter ${missed.ticker} (peso de ${(missed.wb * 100).toFixed(1)}% no índice) custou ${pp(missed.total as number)} p.p.`);
    en.push(`Not owning ${missed.ticker} (${(missed.wb * 100).toFixed(1)}% of the index) cost ${pp(missed.total as number)} pp.`);
  }
  return { pt: pt.join(" "), en: en.join(" ") };
}

/** Portfolio-construction task (worker optask.py) rows edited in POPT's Setup tab. */
export interface Goal { action: "max" | "min"; field: string; tradeoff: number }
export interface Universe { source: string; rule: string; tickers: string[] }
export interface Constraint { field: string; group: string; relative: string; min: number | null; max: number | null; tradeoff: number }
export interface Property { security: string; relative: string; min: number | null; max: number | null; min_hold: number | null; min_trade: number | null; max_trade: number | null; lot: number }
export interface Task {
  name: string; description: string; bench: string; start: string; cash: number; long_only: boolean; cost_bps: number;
  goals: Goal[]; universes: Universe[]; constraints: Constraint[]; properties: Property[];
}

/** A typed number: "", "—" → null; decimal comma accepted; anything else not a number → NaN (the caller flags it). */
export function cellNum(s: string): number | null {
  const x = s.trim().replace(/\s/g, "");
  if (!x || x === "—" || x === "-") return null;
  const v = Number(x.replace(",", "."));
  return Number.isFinite(v) ? v : NaN;
}

/** Tickers typed in a list cell: split on spaces, commas or semicolons, upper-cased, de-duplicated. */
export const tickerList = (s: string): string[] => [...new Set(s.split(/[\s,;]+/).map((x) => x.trim().toUpperCase()).filter(Boolean))];

/** Problems the worker would refuse, found before sending (pt, en). */
export function taskProblems(task: Task): { pt: string; en: string }[] {
  const out: { pt: string; en: string }[] = [];
  if (!task.goals.length) out.push({ pt: "Inclua ao menos um objetivo", en: "Add at least one goal" });
  if (!task.universes.length) out.push({ pt: "Inclua ao menos um universo de negociação", en: "Add at least one trade universe" });
  task.constraints.forEach((c, i) => {
    if ([c.min, c.max].some((x) => x != null && Number.isNaN(x))) out.push({ pt: `Restrição ${i + 1}: número inválido`, en: `Constraint ${i + 1}: invalid number` });
    else if (c.min != null && c.max != null && c.min > c.max) out.push({ pt: `Restrição ${i + 1}: mín > máx`, en: `Constraint ${i + 1}: min > max` });
  });
  task.properties.forEach((p, i) => {
    if ([p.min, p.max, p.min_hold, p.min_trade, p.max_trade].some((x) => x != null && Number.isNaN(x))) out.push({ pt: `Propriedade ${i + 1}: número inválido`, en: `Property ${i + 1}: invalid number` });
    else if (p.min != null && p.max != null && p.min > p.max) out.push({ pt: `Propriedade ${i + 1}: mín > máx`, en: `Property ${i + 1}: min > max` });
  });
  task.universes.forEach((u, i) => {
    if (u.source === "list" && !u.tickers.length) out.push({ pt: `Universo ${i + 1}: lista vazia`, en: `Universe ${i + 1}: empty list` });
  });
  return out;
}
