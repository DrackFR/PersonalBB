// ALOC — pure helpers (no DOM, no settings): sleeve drafts and their checks (the worker's own rules, shown before a save),
// the members text ("PETR4 50, VALE3 50"), numbers typed the Brazilian or the English way, drift classes, donut
// geometry, the untagged suggestions to accept, and the rebalance trade list as CSV. Unit-tested in
// tests/aloc-core.test.ts.

export type Lang = "pt" | "en";
export type Method = "FIXED" | "EW" | "MINVAR" | "RP" | "MAXSHARPE";
export const METHODS: Method[] = ["FIXED", "EW", "MINVAR", "RP", "MAXSHARPE"];
export const OPT_METHODS: Method[] = ["MINVAR", "RP", "MAXSHARPE"];
export const SUM_TOL = 0.01;
export const DEFAULT_BAND = 5;

export interface MemberDraft { ticker: string; weight_pct: number | null }
export interface SleeveDraft {
  id?: number | null; name: string; asset_class: string | null; target_pct: number | null; band_pct: number | null;
  method: Method; opt_window?: string | null; members: MemberDraft[];
}

const tr = (lang: Lang, pt: string, en: string) => (lang === "en" ? en : pt);

/** "1.234,56" / "1,234.56" / "1234.56" / "12,5%" / "R$ 10.000" → number; "" or junk → null. With `lang` "pt" a lone
 *  dot before groups of 3 digits is a thousands mark ("10.000" = 10 000); in "en" it is the decimal point. */
export function parseNum(raw: string | number | null | undefined, lang: Lang = "pt"): number | null {
  if (raw === null || raw === undefined) return null;
  if (typeof raw === "number") return Number.isFinite(raw) ? raw : null;
  let s = raw.trim().replace(/US\$|R\$|%|\s/g, "");
  if (!s) return null;
  const lastComma = s.lastIndexOf(","), lastDot = s.lastIndexOf(".");
  if (lastComma >= 0 && lastDot >= 0) {
    // the later separator is the decimal one
    s = lastComma > lastDot ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
  } else if (lastComma >= 0) {
    s = s.match(/,/g)!.length > 1 ? s.replace(/,/g, "") : s.replace(",", ".");
  } else if ((s.match(/\./g) ?? []).length > 1 || (lang === "pt" && /^-?\d{1,3}(\.\d{3})+$/.test(s))) {
    s = s.replace(/\./g, "");
  }
  if (!/^-?\d+(\.\d+)?$/.test(s)) return null;
  const v = Number(s);
  return Number.isFinite(v) ? v : null;
}

/** "PETR4 50, VALE3 12,5; ITUB4:20%" (weights optional) → members, plus the parts that are not "TICKER [weight]".
 *  Tickers upper-case, duplicates (same ticker without .SA / .US) dropped. */
export function parseMembersChecked(text: string): { members: MemberDraft[]; bad: string[] } {
  const members: MemberDraft[] = [];
  const bad: string[] = [];
  const seen = new Set<string>();
  for (const part of text.split(/[;\n]|,(?!\d)/)) {   // a comma before a digit is a decimal comma ("12,5")
    const p = part.trim();
    if (!p) continue;
    const m = p.match(/^([A-Za-z0-9^][A-Za-z0-9.\-^]*)(?:\s*:\s*|\s+)?(-?\d[\d.,]*)?\s*%?$/);
    if (!m) { bad.push(p); continue; }
    const ticker = m[1].toUpperCase();
    const key = baseTicker(ticker);
    if (seen.has(key)) continue;
    seen.add(key);
    const w = m[2] !== undefined ? parseNum(m[2], "en") : null;
    if (m[2] !== undefined && w === null) { bad.push(p); continue; }
    members.push({ ticker, weight_pct: w });
  }
  return { members, bad };
}

export const parseMembers = (text: string): MemberDraft[] => parseMembersChecked(text).members;

/** Members back to the text field: weights only where they mean something (FIXED). */
export function membersText(members: MemberDraft[], withWeights: boolean, lang: Lang = "pt"): string {
  return members.map((m) => (withWeights && m.weight_pct !== null && m.weight_pct !== undefined
    ? `${m.ticker} ${fmtNum(m.weight_pct, lang)}` : m.ticker)).join(", ");
}

/** A short number: up to 2 decimals, no trailing zeros, the language's decimal mark. */
export function fmtNum(x: number, lang: Lang = "pt"): string {
  const s = String(Math.round(x * 100) / 100);
  return lang === "en" ? s : s.replace(".", ",");
}

/** Ticker without .SA / .US (how the worker matches ledger and model spellings). */
export const baseTicker = (t: string) => {
  const s = t.trim().toUpperCase();
  return s.endsWith(".SA") || s.endsWith(".US") ? s.slice(0, -3) : s;
};

export const targetsSum = (sleeves: SleeveDraft[]) => Math.round(sleeves.reduce((a, s) => a + (s.target_pct ?? 0), 0) * 1e6) / 1e6;

/** The worker's validation, before the save: every problem in the language asked. */
export function draftProblems(sleeves: SleeveDraft[], lang: Lang): string[] {
  const out: string[] = [];
  const names = new Set<string>();
  const where = new Map<string, string>();
  for (const s of sleeves) {
    const name = s.name.trim();
    if (!name) out.push(tr(lang, "classe sem nome", "sleeve without a name"));
    else if (names.has(name.toLowerCase())) out.push(tr(lang, `classe repetida: ${name}`, `sleeve listed twice: ${name}`));
    names.add(name.toLowerCase());
    if (s.target_pct === null || s.target_pct < 0 || s.target_pct > 100) out.push(tr(lang, `${name || "?"}: alvo entre 0 e 100`, `${name || "?"}: target between 0 and 100`));
    if (s.band_pct !== null && (s.band_pct < 0 || s.band_pct > 50)) out.push(tr(lang, `${name}: banda entre 0 e 50 p.p.`, `${name}: band between 0 and 50 p.p.`));
    for (const m of s.members) {
      const b = baseTicker(m.ticker);
      const other = where.get(b);
      if (other !== undefined && other !== name) out.push(tr(lang, `${m.ticker} está em duas classes (${other}, ${name})`, `${m.ticker} is in two sleeves (${other}, ${name})`));
      where.set(b, name);
    }
    if (s.method === "FIXED") {
      if (s.members.some((m) => m.weight_pct === null)) out.push(tr(lang, `${name}: informe o peso de cada ativo (ex.: PETR4 50)`, `${name}: give each member a weight (e.g. PETR4 50)`));
      const w = s.members.reduce((a, m) => a + (m.weight_pct ?? 0), 0);
      if (w > 100 + SUM_TOL) out.push(tr(lang, `${name}: pesos somam ${fmtNum(w, lang)}% (máx. 100%)`, `${name}: weights add up to ${fmtNum(w, lang)}% (max 100%)`));
    }
    if (OPT_METHODS.includes(s.method) && s.members.length < 2) out.push(tr(lang, `${name}: ${s.method} precisa de ao menos 2 ativos`, `${name}: ${s.method} needs at least 2 members`));
  }
  const sum = targetsSum(sleeves);
  if (sleeves.length && Math.abs(sum - 100) > SUM_TOL) {
    const gap = 100 - sum;
    out.push(tr(lang, `alvos somam ${fmtNum(sum, lang)}% — ${gap > 0 ? "faltam" : "sobram"} ${fmtNum(Math.abs(gap), lang)} p.p.`,
      `targets add up to ${fmtNum(sum, lang)}% — ${fmtNum(Math.abs(gap), lang)} p.p. ${gap > 0 ? "missing" : "too many"}`));
  }
  return out;
}

/** The body of POST /api/alloc {op: "update"} for the drafts (weights only for FIXED: the worker owns the others). */
export function draftPayload(sleeves: SleeveDraft[]) {
  return sleeves.map((s) => ({
    id: s.id ?? undefined, name: s.name.trim(), asset_class: s.asset_class || null, target_pct: s.target_pct,
    band_pct: s.band_pct ?? DEFAULT_BAND, method: s.method, opt_window: OPT_METHODS.includes(s.method) ? (s.opt_window || "3Y") : null,
    members: s.members.map((m) => (s.method === "FIXED" ? { ticker: m.ticker, weight_pct: m.weight_pct } : { ticker: m.ticker })),
  }));
}

/** A starting point: the allocation from the scope's example (40 / 30 / 10 / 10 / 10). */
export function exampleSleeves(lang: Lang): SleeveDraft[] {
  const s = (name: string, cls: string | null, target: number, members: MemberDraft[] = [], method: Method = "FIXED"): SleeveDraft =>
    ({ name, asset_class: cls, target_pct: target, band_pct: DEFAULT_BAND, method, members });
  return [
    s(tr(lang, "Ações", "Equities"), "ACOES_BR", 40, [{ ticker: "BOVA11", weight_pct: 100 }]),
    s(tr(lang, "Renda fixa (IPCA+ e pré)", "Fixed income (IPCA+ & fixed)"), "RF_IPCA", 30),
    s(tr(lang, "Dólar", "US dollar"), "DOLAR", 10, [{ ticker: "IVVB11", weight_pct: 100 }]),
    s("Bitcoin", "CRIPTO", 10, [{ ticker: "BTC-BRL.CRYPTO", weight_pct: 100 }]),
    s(tr(lang, "Oportunidades (CDB liq. diária)", "Opportunities (daily-liquidity CDB)"), "RF_POS", 10),
  ];
}

/** "up" (above target), "down" (below), "" — and whether the band is broken. */
export function driftClass(drift: number | null | undefined, band: number | null | undefined): { cls: string; flag: boolean } {
  if (drift === null || drift === undefined || !Number.isFinite(drift)) return { cls: "", flag: false };
  const flag = band !== null && band !== undefined && Math.abs(drift) > band + 1e-9;
  return { cls: Math.abs(drift) < 0.005 ? "" : drift > 0 ? "up" : "down", flag };
}

/** Signed percentage points: "+1,25 p.p." / "−3.40 p.p." */
export function fmtPP(x: number | null | undefined, lang: Lang, digits = 2): string {
  if (x === null || x === undefined || !Number.isFinite(x)) return "—";
  const v = Math.abs(x).toFixed(digits);
  const s = lang === "en" ? v : v.replace(".", ",");
  return `${x > 0.0000001 ? "+" : x < -0.0000001 ? "−" : ""}${s} p.p.`;
}

/** Donut slices: [start, end] angles in radians (0 = 12 o'clock, clockwise) for non-negative values. */
export function donutAngles(values: number[]): [number, number][] {
  const tot = values.reduce((a, v) => a + Math.max(0, v || 0), 0);
  const out: [number, number][] = [];
  let a = 0;
  for (const v of values) {
    const span = tot > 0 ? (Math.max(0, v || 0) / tot) * Math.PI * 2 : 0;
    out.push([a, a + span]);
    a += span;
  }
  return out;
}

/** SVG path of a ring slice between radii r0 < r1 from angle a0 to a1 (radians, 0 = top, clockwise). */
export function arcPath(cx: number, cy: number, r0: number, r1: number, a0: number, a1: number): string {
  if (a1 - a0 >= Math.PI * 2 - 1e-9) a1 = a0 + Math.PI * 2 - 1e-4;   // a full ring: two arcs cannot meet at one point
  const p = (r: number, a: number) => `${(cx + r * Math.sin(a)).toFixed(2)} ${(cy - r * Math.cos(a)).toFixed(2)}`;
  const big = a1 - a0 > Math.PI ? 1 : 0;
  return `M${p(r1, a0)}A${r1} ${r1} 0 ${big} 1 ${p(r1, a1)}L${p(r0, a1)}A${r0} ${r0} 0 ${big} 0 ${p(r0, a0)}Z`;
}

export interface Untagged { ticker: string; suggest?: { sleeve_id: number; name: string } | null }
/** The tag body for every untagged position that has a suggestion. */
export const acceptSuggestions = (rows: Untagged[]) =>
  rows.filter((r) => r.suggest).map((r) => ({ ticker: r.ticker, sleeve_id: r.suggest!.sleeve_id }));

export const rebalanceQuery = (cash: number, mode: "contrib" | "full", frac: boolean) =>
  `cash=${encodeURIComponent(String(Math.round(cash * 100) / 100))}&mode=${mode}${frac ? "&frac=1" : ""}`;

export interface TradeRow {
  action: "BUY" | "SELL" | "CLASS_BUY" | "CLASS_SELL" | "NO_PRICE"; sleeve: string; ticker: string | null; qty: number | null;
  lot: number | null; price: number | null; currency: string | null; price_brl: number | null; value: number | null;
  target_pct: number | null; after_pct: number | null; gain_est: number | null; ir_flag: boolean; reason?: string;
}

export const actionLabel = (a: TradeRow["action"], lang: Lang) => ({
  BUY: tr(lang, "Compra", "Buy"), SELL: tr(lang, "Venda", "Sell"), CLASS_BUY: tr(lang, "Aportar na classe", "Add to sleeve"),
  CLASS_SELL: tr(lang, "Reduzir na classe", "Trim sleeve"), NO_PRICE: tr(lang, "Sem preço", "No price"),
}[a] ?? a);

/** Why a target snapshot was logged (the worker stores "create", "update" or "recalc <METHOD> <window>"). */
export function historyReason(reason: string | null | undefined, lang: Lang): string {
  const r = (reason ?? "").trim();
  if (r === "create") return tr(lang, "criação", "created");
  if (r === "update") return tr(lang, "edição", "edited");
  const m = /^recalc\s+(.*)$/.exec(r);
  if (m) return `${tr(lang, "recálculo", "recalc")} ${m[1]}`;
  return r;
}

/** The trade list as a CSV table (the Rebalancear tab's export): raw numbers, the action in the user's language. */
export function tradesCsv(rows: TradeRow[], lang: Lang, model: string) {
  return {
    name: `aloc_rebalance_${model.replace(/[^\w-]+/g, "_").slice(0, 40)}`,
    header: lang === "en"
      ? ["Action", "Sleeve", "Ticker", "Qty", "Lot", "Price", "Currency", "Price BRL", "Value BRL", "Target %", "After %", "Est. gain BRL", "Tax flag"]
      : ["Ação", "Classe", "Ticker", "Qtde", "Lote", "Preço", "Moeda", "Preço R$", "Valor R$", "Alvo %", "Depois %", "Lucro est. R$", "IR"],
    rows: rows.map((r) => [actionLabel(r.action, lang), r.sleeve, r.ticker ?? "", r.qty, r.lot, r.price, r.currency ?? "", r.price_brl,
      r.value, r.target_pct, r.after_pct, r.gain_est, r.ir_flag ? tr(lang, "sim", "yes") : ""]),
  };
}
