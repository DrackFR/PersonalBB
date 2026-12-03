// BT <GO> (Backtesting & Optimization): the pure part — no DOM, no imports — so the Node test runner loads it directly
// (tests/bt-core.test.ts). Screen state and its command tails, the request bodies of /api/bt/run and /api/bt/optimize
// (the contract of worker bt_engine.py: flat rules { kind, ...params }, its settings keys, DAILY/WEEKLY, upper-case
// sub-panel ids), the rule catalogue of the factor builder (bt_engine.RULE_DEFAULTS, same bounds and orderings),
// readers of the answer (a few spellings accepted), trade filters and sorting, client-side fallback statistics, the
// studies of the bottom pane, the scatter's scales, ticks and Pareto frontier, and the Monte Carlo readers. The
// screen itself is bt.ts.

// ------------------------------------------------------------------------------------------------ types

export type Freq = "D" | "W";
export type Side = "LONG" | "SHORT" | "LS";
export type Logic = "AND" | "OR";
export type Exec = "OPEN" | "CLOSE";
export type Sizing = "PCT_EQUITY" | "FIXED" | "VOL_TARGET";
export type Lang = "pt" | "en";
export type Bi = [pt: string, en: string];

/** A rule of the factor builder: `type` is the worker's rule kind ("sma_cross"); `id` is the screen's own handle.
 *  Wire format: { kind, ...params } (ruleWire). */
export interface BtRule { id: string; type: string; params: Record<string, number | string> }

/** bt_engine.DEFAULT_SETTINGS, same keys. */
export interface BtSettings {
  initial_capital: number; side: Side; exec: Exec; sizing: Sizing; size_value: number; vol_target_pct: number;
  cost_bps: number; slip_bps: number; borrow_pa: number;
  stop_loss_pct: number | null; take_profit_pct: number | null; trailing_stop_pct: number | null; max_hold_bars: number | null;
}

export interface BtState {
  ticker: string; period: string; start: string | null; end: string | null; today: boolean; freq: Freq;
  title: string; presetId: string | null; rules: BtRule[]; logic: Logic; settings: BtSettings;
  subPanels: string[]; benchmarks: string[]; objective: string; maxTrials: number; mcScenarios: number; autoOptimize: boolean;
}

export interface BtPreset {
  id: string; name: string; name_pt?: string; category?: string; description?: string; description_pt?: string;
  rules?: unknown[]; logic?: string; settings?: Record<string, unknown>; sub_panels?: string[];
}

export interface BtTrade {
  n: number; side: "LONG" | "SHORT"; entryDate: string; entryPx: number | null; exitDate: string | null; exitPx: number | null;
  bars: number | null; gross: number | null; costs: number | null; net: number | null; pct: number | null;
  mae: number | null; mfe: number | null; reason: string; open: boolean;
}

// ------------------------------------------------------------------------------------------------ constants

export const PERIODS = ["1Y", "2Y", "3Y", "5Y", "10Y", "15Y", "20Y", "MAX"];
export const FREQS: Freq[] = ["D", "W"];
export const SIDES: Side[] = ["LONG", "SHORT", "LS"];
export const SIZINGS: Sizing[] = ["PCT_EQUITY", "FIXED", "VOL_TARGET"];
export const EXECS: Exec[] = ["OPEN", "CLOSE"];
export const MC_CHOICES = [1000, 2500, 5000];
/** Parameter combinations asked of the optimiser (the worker runs at most 600 of them). */
export const TRIAL_CHOICES = [100, 250, 600];
export const BENCH_CHOICES = ["BH", "SPY.US", "IBOV.IDX", "CDI.IDX"];
export const MAX_BENCHMARKS = 16;
export const MAX_RULES = 32;
export const OBJECTIVES: { id: string; label: Bi }[] = [
  { id: "sharpe", label: ["Sharpe", "Sharpe"] },
  { id: "sortino", label: ["Sortino", "Sortino"] },
  { id: "calmar", label: ["Calmar", "Calmar"] },
  { id: "total_return", label: ["Retorno total", "Total return"] },
  { id: "cagr", label: ["CAGR", "CAGR"] },
  { id: "profit_factor", label: ["Fator de lucro", "Profit factor"] },
  { id: "win_ratio_pct", label: ["% Vencedoras", "Win ratio"] },
  { id: "min_dd", label: ["Menor queda máx.", "Smallest max DD"] },
];
/** The worker's sub-panel ids (bt_engine accepts these, upper-cased; its answer gives them lower-case). */
export const SUB_PANELS: { id: string; label: Bi }[] = [
  { id: "ROC_MA", label: ["ROC da MM", "ROC of MA"] },
  { id: "VOL_3M", label: ["Vol 3M", "3M Vol"] },
  { id: "RSI_14", label: ["IFR (14)", "RSI (14)"] },
  { id: "DRAWDOWN", label: ["Drawdown", "Drawdown"] },
  { id: "EXPOSURE", label: ["Exposição", "Exposure"] },
];
export const TRADE_FILTERS = ["ALL", "LONG", "SHORT", "WIN", "LOSS"] as const;
export type TradeFilter = typeof TRADE_FILTERS[number];

export const DEFAULT_SETTINGS: BtSettings = {
  initial_capital: 100_000, side: "LONG", exec: "OPEN", sizing: "PCT_EQUITY", size_value: 100, vol_target_pct: 15,
  cost_bps: 5, slip_bps: 5, borrow_pa: 0,
  stop_loss_pct: null, take_profit_pct: null, trailing_stop_pct: null, max_hold_bars: null,
};

// ------------------------------------------------------------------------------------------------ rule catalogue

export interface ParamSpec { key: string; label: Bi; def: number | string; min?: number; max?: number; step?: number; choices?: string[]; text?: boolean }
export interface RuleSpec { type: string; label: Bi; hint: Bi; params: ParamSpec[] }

// bt_engine bounds: whole numbers 1–2,520 (HMM states 2–6); RSI levels 0–100; k / mult / max vol 0.01–1,000.
const I = (key: string, label: Bi, def: number, min = 1, max = 2520): ParamSpec => ({ key, label, def, min, max, step: 1 });
const F = (key: string, label: Bi, def: number, min: number, max: number, step = 0.1): ParamSpec => ({ key, label, def, min, max, step });
const C = (key: string, label: Bi, def: string, choices: string[]): ParamSpec => ({ key, label, def, choices });
const BARS: Bi = ["Barras", "Bars"];
const MA_TYPE = C("ma_type", ["Tipo", "Type"], "SMA", ["SMA", "EMA"]);

/** The 15 rule kinds of bt_engine.RULE_DEFAULTS, with their defaults (unknown kinds the worker sends are kept as-is). */
export const RULE_TYPES: RuleSpec[] = [
  { type: "sma_cross", label: ["Cruzamento de médias simples", "SMA cross"], hint: ["Comprado com a média rápida acima da lenta", "Long while the fast average is above the slow one"],
    params: [I("fast", ["Rápida", "Fast"], 50), I("slow", ["Lenta", "Slow"], 200)] },
  { type: "ema_cross", label: ["Cruzamento de médias exponenciais", "EMA cross"], hint: ["Comprado com a exponencial rápida acima da lenta", "Long while the fast EMA is above the slow one"],
    params: [I("fast", ["Rápida", "Fast"], 12), I("slow", ["Lenta", "Slow"], 26)] },
  { type: "ma_lagged", label: ["Média defasada", "MA lagged"], hint: ["Média de hoje acima dela mesma k barras atrás", "Today's average above itself k bars ago"],
    params: [I("period", BARS, 50), I("lag", ["Defasagem", "Lag"], 5), MA_TYPE] },
  { type: "price_vs_ma", label: ["Preço × média", "Price vs MA"], hint: ["Comprado com o preço acima da média", "Long while the price is above its average"],
    params: [I("period", BARS, 200), MA_TYPE] },
  { type: "rsi", label: ["IFR (RSI)", "RSI"], hint: ["Compra abaixo do piso, vende acima do teto", "Long below the floor, short above the ceiling"],
    params: [I("period", BARS, 14), F("low", ["Piso", "Low"], 30, 0, 100, 1), F("high", ["Teto", "High"], 70, 0, 100, 1)] },
  { type: "macd", label: ["MACD", "MACD"], hint: ["Comprado com o MACD acima da linha de sinal", "Long while MACD is above its signal line"],
    params: [I("fast", ["Rápida", "Fast"], 12), I("slow", ["Lenta", "Slow"], 26), I("signal", ["Sinal", "Signal"], 9)] },
  { type: "bollinger", label: ["Bandas de Bollinger", "Bollinger bands"], hint: ["Reversão: contra as bandas; rompimento: a favor", "Reversion: fade the bands; breakout: follow them"],
    params: [I("period", BARS, 20), F("k", ["Desvios", "Std devs"], 2, 0.01, 1000), C("mode", ["Modo", "Mode"], "REVERSION", ["REVERSION", "BREAKOUT"])] },
  { type: "donchian", label: ["Rompimento de Donchian", "Donchian breakout"], hint: ["Segue o rompimento do canal das n barras anteriores", "Follows breaks of the prior n-bar channel"],
    params: [I("period", BARS, 20)] },
  { type: "keltner", label: ["Canal de Keltner", "Keltner channel"], hint: ["Rompimento do canal média ± múltiplo do ATR", "Breaks of the average ± ATR-multiple channel"],
    params: [I("period", BARS, 20), I("atr_period", ["ATR (barras)", "ATR (bars)"], 10), F("mult", ["Múltiplo", "Multiple"], 2, 0.01, 1000)] },
  { type: "supertrend", label: ["Supertendência", "Supertrend"], hint: ["Segue a direção da supertendência pelo ATR", "Follows the ATR-based supertrend"],
    params: [I("period", BARS, 10), F("mult", ["Múltiplo", "Multiple"], 3, 0.01, 1000)] },
  { type: "roc", label: ["Momento (ROC)", "Momentum (ROC)"], hint: ["Variação % de n barras acima do limiar", "n-bar % change above the threshold"],
    params: [I("period", BARS, 20), F("threshold", ["Limiar %", "Threshold %"], 0, -1000, 1000, 0.5)] },
  { type: "zscore", label: ["Reversão por z-score", "Z-score reversion"], hint: ["Entra com z abaixo do z de entrada, sai no z de saída", "Enter below the entry z, exit at the exit z"],
    params: [I("period", BARS, 20), F("entry_z", ["z de entrada", "Entry z"], -1.5, -1000, 1000), F("exit_z", ["z de saída", "Exit z"], 0, -1000, 1000)] },
  { type: "vol_filter", label: ["Filtro de volatilidade", "Volatility filter"], hint: ["Só opera com a vol anualizada até o teto", "Trade only while annualised vol is at or below the cap"],
    params: [I("period", BARS, 20), F("max_vol_pct", ["Teto % a.a.", "Cap % p.a."], 35, 0.01, 1000, 1)] },
  { type: "regime_hmm", label: ["Regime (HMM)", "Regime (HMM)"], hint: ["Comprado só nos estados de alta do HMM", "Long only in the HMM's up states"],
    params: [I("k", ["Estados", "States"], 4, 2, 6)] },
  { type: "bench_rel", label: ["Força relativa", "Relative strength"], hint: ["Comprado quando supera o índice em n barras", "Long while beating the benchmark over n bars"],
    params: [{ key: "benchmark", label: ["Índice", "Benchmark"], def: "SPY.US", text: true }, I("period", BARS, 63)] },
];

export const ruleSpec = (type: string): RuleSpec | undefined => RULE_TYPES.find((r) => r.type === type.toLowerCase());

let ruleSeq = 0;
/** A fresh rule of `type` with the catalogue's defaults (unknown type: no parameters). */
export function newRule(type: string, params: Record<string, number | string> = {}): BtRule {
  const spec = ruleSpec(type);
  const base: Record<string, number | string> = {};
  for (const p of spec?.params ?? []) base[p.key] = p.def;
  ruleSeq += 1;
  return { id: `r${Date.now().toString(36)}${ruleSeq}`, type: (spec?.type ?? type).toLowerCase(), params: { ...base, ...params } };
}

/** Accepts the worker's flat { kind, fast, slow } (also { type, params: {...} }); a string is a bare kind. Choice
 *  parameters are upper-cased (the worker answers "reversion", accepts "REVERSION"). */
export function normalizeRule(raw: unknown, i = 0): BtRule | null {
  if (typeof raw === "string") return raw.trim() ? { ...newRule(raw.trim()), id: `r${i}` } : null;
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, any>;
  const type = String(r.kind ?? r.type ?? r.rule ?? "").toLowerCase();
  if (!type) return null;
  const params: Record<string, number | string> = {};
  const src = r.params && typeof r.params === "object" ? r.params : r;
  for (const [k, v] of Object.entries(src)) {
    if (["type", "kind", "rule", "id", "role", "params", "label", "name"].includes(k)) continue;
    if (typeof v === "number" || typeof v === "string") params[k] = v;
  }
  const spec = ruleSpec(type);
  for (const p of spec?.params ?? []) {
    if (params[p.key] === undefined) params[p.key] = p.def;
    else if (p.choices && typeof params[p.key] === "string") params[p.key] = String(params[p.key]).toUpperCase();
  }
  return { id: String(r.id ?? `r${i}`), type, params };
}

/** "SMA cross (50, 200)" — a rule on one line (chips, titles, CSV metadata). */
export function ruleText(r: BtRule, lang: Lang = "en"): string {
  const spec = ruleSpec(r.type);
  const name = spec ? spec.label[lang === "en" ? 1 : 0] : r.type;
  const vals = (spec?.params.map((p) => r.params[p.key]) ?? Object.values(r.params)).filter((x) => x !== undefined && x !== "");
  return vals.length ? `${name} (${vals.join(", ")})` : name;
}

/** What the worker would refuse in a rule set (its bounds and orderings), in both languages; null when it is fine. */
export function ruleProblem(rules: BtRule[]): Bi | null {
  if (!rules.length) return ["Inclua ao menos uma regra.", "Add at least one rule."];
  if (rules.length > MAX_RULES) return [`No máximo ${MAX_RULES} regras.`, `At most ${MAX_RULES} rules.`];
  for (const [i, r] of rules.entries()) {
    const spec = ruleSpec(r.type);
    const n = `#${i + 1}`;
    if (!spec) return [`Regra ${n}: tipo desconhecido (${r.type}).`, `Rule ${n}: unknown kind (${r.type}).`];
    for (const p of spec.params) {
      const x = r.params[p.key];
      if (p.choices) { if (!p.choices.includes(String(x).toUpperCase())) return [`Regra ${n}: ${p.label[0]} inválido.`, `Rule ${n}: invalid ${p.label[1]}.`]; continue; }
      if (p.text) { if (typeof x !== "string" || !x.trim()) return [`Regra ${n}: informe ${p.label[0]}.`, `Rule ${n}: set ${p.label[1]}.`]; continue; }
      const v = Number(x);
      if (!Number.isFinite(v) || (p.min != null && v < p.min) || (p.max != null && v > p.max) || (p.step === 1 && v !== Math.round(v)))
        return [`Regra ${n}: ${p.label[0]} fora de ${p.min}–${p.max}.`, `Rule ${n}: ${p.label[1]} outside ${p.min}–${p.max}.`];
    }
    const g = (k: string, d: number) => (r.params[k] === undefined ? d : Number(r.params[k]));
    if (!(g("fast", 0) < g("slow", 1)) || !(g("low", 0) < g("high", 100)) || !(g("entry_z", -1) < g("exit_z", 0)))
      return [`Regra ${n}: rápida < lenta, piso < teto e z de entrada < z de saída.`, `Rule ${n}: fast < slow, low < high and entry z < exit z.`];
  }
  return null;
}

// ------------------------------------------------------------------------------------------------ state & tails

const ISO = /^\d{4}-\d{2}-\d{2}$/;

export function defaultState(ticker = ""): BtState {
  return {
    ticker, period: "5Y", start: null, end: null, today: true, freq: "D", title: "", presetId: null,
    rules: [newRule("sma_cross")], logic: "AND", settings: { ...DEFAULT_SETTINGS },
    subPanels: ["ROC_MA", "DRAWDOWN"], benchmarks: ["BH"], objective: "sharpe", maxTrials: 600, mcScenarios: 1000, autoOptimize: false,
  };
}

/** A deep copy (the screen's Clone, and so an edit never leaks into a saved strategy). */
export const cloneState = (s: BtState): BtState => JSON.parse(JSON.stringify(s)) as BtState;

/** Tails: [period] [D|W] [LONG|SHORT|LS] [OPT] [PRESET=id] [SAVED=id] [FROM=YYYY-MM-DD] [TO=YYYY-MM-DD] [MC=n] [TRIALS=n] [OBJ=sharpe]. */
export function parseBtTails(tails: string[], ticker = ""): BtState & { presetTail: string | null; savedTail: string | null; explicitSide: Side | null } {
  const s = defaultState(ticker);
  let presetTail: string | null = null;
  let savedTail: string | null = null;
  let explicitSide: Side | null = null;
  for (const raw of tails) {
    const x = raw.trim();
    const up = x.toUpperCase();
    if (PERIODS.includes(up)) s.period = up;
    else if (up === "D" || up === "W") s.freq = up;
    else if (up === "LONG" || up === "SHORT" || up === "LS") { s.settings.side = up; explicitSide = up; }
    else if (up === "OPT") s.autoOptimize = true;
    else {
      const m = /^([A-Z]+)=(.+)$/i.exec(x);
      if (!m) continue;
      const k = m[1].toUpperCase(), val = m[2];
      if (k === "PRESET") presetTail = val.toLowerCase();
      else if (k === "SAVED") savedTail = val;
      else if (k === "FROM" && ISO.test(val)) s.start = val;
      else if (k === "TO" && ISO.test(val)) { s.end = val; s.today = false; }
      else if (k === "MC" && Number(val) > 0) s.mcScenarios = Math.round(Number(val));
      else if (k === "TRIALS" && Number(val) > 0) s.maxTrials = Math.round(Number(val));
      else if (k === "OBJ") s.objective = val.toLowerCase();
    }
  }
  s.presetId = presetTail;
  return { ...s, presetTail, savedTail, explicitSide };
}

/** The state back to tails (only what differs from the defaults), the inverse of parseBtTails. */
export function toBtTails(s: BtState): string[] {
  const d = defaultState();
  const out: string[] = [];
  if (s.period !== d.period) out.push(s.period);
  if (s.freq !== d.freq) out.push(s.freq);
  if (s.settings.side !== d.settings.side) out.push(s.settings.side);
  if (s.presetId) out.push(`PRESET=${s.presetId}`);
  if (s.start) out.push(`FROM=${s.start}`);
  if (s.end && !s.today) out.push(`TO=${s.end}`);
  if (s.mcScenarios !== d.mcScenarios) out.push(`MC=${s.mcScenarios}`);
  if (s.maxTrials !== d.maxTrials) out.push(`TRIALS=${s.maxTrials}`);
  if (s.objective !== d.objective) out.push(`OBJ=${s.objective}`);
  if (s.autoOptimize) out.push("OPT");
  return out;
}

/** The start date a period stands for, counted back from `today` (YYYY-MM-DD); MAX = null (all the history). */
export function periodStart(period: string, today: string): string | null {
  const m = /^(\d+)Y$/.exec(period);
  if (!m || !ISO.test(today)) return null;
  const y = Number(today.slice(0, 4)) - Number(m[1]);
  const md = today.slice(5);
  // 29 Feb back to a non-leap year: 28 Feb
  const leap = (yy: number) => (yy % 4 === 0 && yy % 100 !== 0) || yy % 400 === 0;
  return `${String(y).padStart(4, "0")}-${md === "02-29" && !leap(y) ? "02-28" : md}`;
}

/** A preset's rules, logic, settings and studies on top of the current state (the security and dates stay). */
export function applyPreset(s: BtState, p: BtPreset, lang: Lang = "en"): BtState {
  const out = cloneState(s);
  const rules = (p.rules ?? []).map((r, i) => normalizeRule(r, i)).filter((r): r is BtRule => r !== null);
  if (rules.length) out.rules = rules;
  out.logic = String(p.logic ?? "AND").toUpperCase() === "OR" ? "OR" : "AND";
  out.settings = mergeSettings(out.settings, p.settings ?? {});
  if (Array.isArray(p.sub_panels) && p.sub_panels.length) out.subPanels = p.sub_panels.map((x) => String(x).toUpperCase());
  out.presetId = p.id;
  out.title = (lang === "pt" ? p.name_pt : null) ?? p.name ?? p.id;
  return out;
}

const numOr = (x: unknown, dflt: number | null): number | null => {
  if (x === null || x === "" || x === undefined) return dflt;
  const n = typeof x === "number" ? x : Number(String(x).replace(",", "."));
  return Number.isFinite(n) ? n : dflt;
};

/** Settings from the worker, a preset or a saved strategy (only known keys, enums and numbers checked) over `base`.
 *  Older spellings are read too: capital, execution, slippage_bps, borrow_pct, size. */
export function mergeSettings(base: BtSettings, patch: Record<string, unknown>): BtSettings {
  const out: BtSettings = { ...base };
  const up = (x: unknown) => String(x ?? "").toUpperCase();
  const pickKey = (...ks: string[]) => ks.find((k) => k in patch);
  if (SIDES.includes(up(patch.side) as Side)) out.side = up(patch.side) as Side;
  const sz = up(patch.sizing);
  if (SIZINGS.includes(sz as Sizing)) out.sizing = sz as Sizing;
  const ex = pickKey("exec", "execution");
  if (ex && EXECS.includes(up(patch[ex]) as Exec)) out.exec = up(patch[ex]) as Exec;
  const nums: [keyof BtSettings, string[]][] = [["initial_capital", ["initial_capital", "capital"]], ["size_value", ["size_value", "size"]],
    ["vol_target_pct", ["vol_target_pct"]], ["cost_bps", ["cost_bps"]], ["slip_bps", ["slip_bps", "slippage_bps"]], ["borrow_pa", ["borrow_pa", "borrow_pct"]]];
  for (const [k, aliases] of nums) {
    const key = pickKey(...aliases);
    if (key) (out as any)[k] = numOr(patch[key], base[k] as number) ?? base[k];
  }
  for (const k of ["stop_loss_pct", "take_profit_pct", "trailing_stop_pct", "max_hold_bars"] as const)
    if (k in patch) { const v = numOr(patch[k], null); out[k] = v != null && v > 0 ? (k === "max_hold_bars" ? Math.max(1, Math.round(v)) : v) : null; }
  return out;
}

/** A rule as bt_engine reads it: { kind, ...params }; numbers stay numbers, choices upper-case, tickers trimmed. */
export function ruleWire(r: BtRule): Record<string, number | string> {
  const spec = ruleSpec(r.type);
  const out: Record<string, number | string> = { kind: r.type };
  for (const [k, v] of Object.entries(r.params)) {
    const p = spec?.params.find((x) => x.key === k);
    out[k] = p?.choices ? String(v).toUpperCase() : p?.text ? String(v).trim().toUpperCase() : typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : v;
  }
  return out;
}

/** POST /api/bt/run body. */
export function buildRunBody(s: BtState, today?: string) {
  const start = s.start ?? (today ? periodStart(s.period, today) : null);
  return {
    ticker: s.ticker,
    ...(start ? { start } : {}),
    ...(s.end && !s.today ? { end: s.end } : {}),
    freq: s.freq === "W" ? "WEEKLY" : "DAILY",
    ...(s.title ? { title: s.title } : {}),
    rules: s.rules.map(ruleWire),
    logic: s.logic,
    settings: { ...s.settings },
    benchmarks: s.benchmarks.slice(0, MAX_BENCHMARKS),
    sub_panels: s.subPanels.slice(0, 5),
  };
}

/** POST /api/bt/optimize body. */
export function buildOptimizeBody(s: BtState, today?: string, seed = 7) {
  const { title: _title, sub_panels: _sp, ...run } = buildRunBody(s, today);
  return { ...run, objective: s.objective, max_trials: s.maxTrials, mc_scenarios: s.mcScenarios, seed };
}

/** A saved strategy (POST /api/bt/strategies {action: "save"}). */
export function strategyOf(s: BtState, name: string, id?: string) {
  return { ...(id ? { id } : {}), name, ticker: s.ticker, rules: s.rules.map(ruleWire), logic: s.logic, settings: { ...s.settings },
           sub_panels: [...s.subPanels], benchmarks: [...s.benchmarks], freq: s.freq };
}

/** Apply an optimiser point's parameters: its own rules when it carries them (bt_engine does), else its `params` mapped
 *  onto the rules ("1.fast" = rule 1 as bt_engine numbers them, "r1.fast" by id, "sma_cross.fast" by kind, or a bare
 *  "fast" = the first rule with that parameter), and its settings. */
export function applyPointParams(s: BtState, point: Record<string, any>): BtState {
  const out = cloneState(s);
  let own = false;
  if (Array.isArray(point.rules) && point.rules.length) {
    const rules = point.rules.map((r: unknown, i: number) => normalizeRule(r, i)).filter((r: BtRule | null): r is BtRule => r !== null);
    if (rules.length) { out.rules = rules; own = true; }
  }
  const params = !own && point.params && typeof point.params === "object" ? point.params as Record<string, unknown> : null;
  if (params) {
    for (const [key, val] of Object.entries(params)) {
      if (typeof val !== "number" && typeof val !== "string") continue;
      const dot = key.lastIndexOf(".");
      const head = dot >= 0 ? key.slice(0, dot) : null, p = dot >= 0 ? key.slice(dot + 1) : key;
      const target = head == null ? out.rules.find((r) => p in r.params)
        : out.rules.find((r) => r.id === head) ?? (/^\d+$/.test(head) ? out.rules[Number(head) - 1] : undefined)
          ?? out.rules.find((r) => r.type === head.toLowerCase());
      if (target) target.params[p] = val;
      else if (head == null) Object.assign(out.settings, mergeSettings(out.settings, { [p]: val }));
    }
  }
  if (point.settings && typeof point.settings === "object") out.settings = mergeSettings(out.settings, point.settings);
  return out;
}

// ------------------------------------------------------------------------------------------------ readers

/** First finite number among `keys` of `o` (null when none). */
export function pick(o: unknown, ...keys: string[]): number | null {
  if (!o || typeof o !== "object") return null;
  const r = o as Record<string, unknown>;
  for (const k of keys) {
    const v = r[k];
    if (typeof v === "number" && Number.isFinite(v)) return v;
    if (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v))) return Number(v);
  }
  return null;
}

const str = (o: Record<string, unknown>, ...keys: string[]): string | null => {
  for (const k of keys) { const v = o[k]; if (typeof v === "string" && v) return v; if (typeof v === "number") return String(v); }
  return null;
};

/** One trade from the worker, whatever the spelling of its fields. `n` counts from 1. */
export function normalizeTrade(raw: Record<string, unknown>, i: number): BtTrade {
  const sd = raw.side ?? raw.direction ?? raw.dir;
  const short = typeof sd === "number" ? sd < 0 : /^s/i.test(String(sd ?? ""));
  const net = pick(raw, "net_pnl", "pnl", "net");
  const costs = pick(raw, "costs", "cost", "fees");
  const gross = pick(raw, "gross_pnl", "gross") ?? (net != null && costs != null ? net + costs : null);
  let pct = pick(raw, "pct_pnl", "pnl_pct", "ret_pct", "return_pct");
  if (pct == null) { const r = pick(raw, "ret", "return"); pct = r == null ? null : r * 100; }
  const exitDate = str(raw, "exit_date", "exit", "exit_time");
  return {
    n: pick(raw, "id", "n", "num", "index") ?? i + 1,
    side: short ? "SHORT" : "LONG",
    entryDate: str(raw, "entry_date", "entry", "entry_time") ?? "",
    entryPx: pick(raw, "entry_px", "entry_price"),
    exitDate,
    exitPx: pick(raw, "exit_px", "exit_price"),
    bars: pick(raw, "bars", "num_bars", "sessions", "duration"),
    gross, costs, net, pct,
    mae: pick(raw, "mae_pct", "mae"),
    mfe: pick(raw, "mfe_pct", "mfe"),
    reason: str(raw, "reason", "exit_reason") ?? "",
    open: raw.open === true || !exitDate,
  };
}

export function filterTrades(trades: BtTrade[], f: TradeFilter): BtTrade[] {
  switch (f) {
    case "LONG": return trades.filter((x) => x.side === "LONG");
    case "SHORT": return trades.filter((x) => x.side === "SHORT");
    case "WIN": return trades.filter((x) => (x.net ?? x.pct ?? 0) > 0);
    case "LOSS": return trades.filter((x) => (x.net ?? x.pct ?? 0) < 0);
    default: return trades.slice();
  }
}

/** Sorted copy; missing values always last; strings compare as text (dates as ISO). */
export function sortTrades(trades: BtTrade[], key: keyof BtTrade, dir: 1 | -1): BtTrade[] {
  return trades.slice().sort((a, b) => {
    const x = a[key], y = b[key];
    const nx = x === null || x === undefined || x === "", ny = y === null || y === undefined || y === "";
    if (nx || ny) return nx === ny ? a.n - b.n : nx ? 1 : -1;
    const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return c === 0 ? a.n - b.n : c * dir;
  });
}

// ------------------------------------------------------------------------------------------------ statistics

export type StatFmt = "int" | "money" | "pct" | "ratio" | "bars" | "date";
export interface StatRow { key: string; label: Bi; fmt: StatFmt; aliases?: string[]; sign?: boolean }

/** The Long | Short | Total table of the Statistics tab, in the order of Bloomberg BT's summary and additional stats. */
export const STAT_ROWS: StatRow[] = [
  { key: "trades", label: ["Operações", "Trades"], fmt: "int", aliases: ["num_trades", "n_trades"] },
  { key: "wins", label: ["Ganhos", "Wins"], fmt: "int", aliases: ["num_wins"] },
  { key: "losses", label: ["Perdas", "Losses"], fmt: "int", aliases: ["num_losses"] },
  { key: "pnl", label: ["L&P", "P&L"], fmt: "money", sign: true, aliases: ["net_pnl", "total_pnl"] },
  { key: "pct_pnl", label: ["% L&P", "% P&L"], fmt: "pct", sign: true, aliases: ["pnl_pct"] },
  { key: "avg_pnl", label: ["L&P médio", "Avg P&L"], fmt: "money", sign: true },
  { key: "total_wins", label: ["Total dos ganhos", "Total Wins"], fmt: "money", sign: true },
  { key: "total_losses", label: ["Total das perdas", "Total Losses"], fmt: "money", sign: true },
  { key: "avg_win", label: ["Ganho médio", "Avg Win"], fmt: "money", sign: true },
  { key: "avg_loss", label: ["Perda média", "Avg Loss"], fmt: "money", sign: true },
  { key: "max_win", label: ["Maior ganho", "Max Win"], fmt: "money", sign: true },
  { key: "max_loss", label: ["Maior perda", "Max Loss"], fmt: "money", sign: true },
  { key: "num_bars", label: ["Nº de barras", "Num Bars"], fmt: "int", aliases: ["bars"] },
  { key: "avg_duration", label: ["Duração média", "Avg Duration"], fmt: "bars", aliases: ["avg_bars"] },
  { key: "sharpe", label: ["Índice de Sharpe", "Sharpe Ratio"], fmt: "ratio", aliases: ["sharpe_ratio"] },
  { key: "sortino", label: ["Índice de Sortino", "Sortino Ratio"], fmt: "ratio", aliases: ["sortino_ratio"] },
  { key: "calmar", label: ["Calmar", "Calmar"], fmt: "ratio", aliases: ["calmar_ratio"] },
  { key: "profit_factor", label: ["Fator de lucro", "Profit Factor"], fmt: "ratio" },
  { key: "total_return", label: ["Retorno total", "Total Return"], fmt: "pct", sign: true, aliases: ["total_return_pct"] },
  { key: "max_return", label: ["% Retorno máx.", "% Max Return"], fmt: "pct", sign: true, aliases: ["max_return_pct"] },
  { key: "min_return", label: ["% Retorno mín.", "% Min Return"], fmt: "pct", sign: true, aliases: ["min_return_pct"] },
  { key: "pct_winning", label: ["% Vencedoras", "% Winning Ratio"], fmt: "pct", aliases: ["win_ratio_pct", "win_rate_pct", "winning_ratio"] },
  { key: "pct_losing", label: ["% Perdedoras", "% Losing Ratio"], fmt: "pct", aliases: ["loss_ratio_pct", "loss_rate_pct", "losing_ratio"] },
  { key: "cagr", label: ["CAGR %", "CAGR %"], fmt: "pct", sign: true, aliases: ["cagr_pct"] },
  { key: "ann_vol", label: ["Vol. anual %", "Ann. Vol %"], fmt: "pct", aliases: ["ann_vol_pct"] },
  { key: "max_dd", label: ["% Queda máx.", "% Max DD"], fmt: "pct", aliases: ["max_dd_pct", "max_drawdown_pct"] },
  { key: "max_dd_length", label: ["Duração queda máx.", "Max DD Length"], fmt: "bars", aliases: ["max_dd_len"] },
  { key: "recover_from_max_dd", label: ["Recuperação da queda máx.", "Recover From Max DD"], fmt: "date", aliases: ["recovery_date"] },
  { key: "max_dd_recover_period", label: ["Período de recuperação", "Max DD Recover Period"], fmt: "bars", aliases: ["recovery_bars"] },
  { key: "max_increase", label: ["% Alta máx.", "% Max Increase"], fmt: "pct", sign: true, aliases: ["max_increase_pct", "max_runup_pct"] },
  { key: "max_increase_length", label: ["Duração alta máx.", "Max Increase Length"], fmt: "bars", aliases: ["max_runup_len"] },
  { key: "exposure", label: ["% Exposição", "Exposure %"], fmt: "pct", aliases: ["exposure_pct"] },
  { key: "total_costs", label: ["Custos totais", "Total Costs"], fmt: "money", aliases: ["costs"] },
];

export type SideKey = "long" | "short" | "total";
export const STAT_SIDES: SideKey[] = ["long", "short", "total"];

/** A cell of the statistics table from stats.summary / stats.additional, either side-major ({long: {trades}}) or
 *  metric-major ({trades: {long}}), falling back to the client-side trade statistics. */
export function statValue(stats: any, side: SideKey, row: StatRow, fallback?: Record<SideKey, Record<string, number | string | null>>): number | string | null {
  const keys = [row.key, ...(row.aliases ?? [])];
  for (const part of [stats?.summary, stats?.additional, stats]) {
    if (!part || typeof part !== "object") continue;
    for (const k of keys) {
      const a = part[side]?.[k] ?? part[side.toUpperCase()]?.[k] ?? part[side[0].toUpperCase() + side.slice(1)]?.[k];
      if (a !== undefined && a !== null) return a;
      const b = part[k];
      if (b && typeof b === "object") {
        const c = b[side] ?? b[side.toUpperCase()];
        if (c !== undefined && c !== null) return c;
      }
    }
  }
  const f = fallback?.[side];
  if (f) for (const k of keys) if (f[k] !== undefined && f[k] !== null) return f[k];
  return null;
}

/** Trade statistics computed in the screen from the trade list (used when the worker leaves a cell out). */
export function tradeStats(trades: BtTrade[]): Record<SideKey, Record<string, number | null>> {
  const one = (ts: BtTrade[]) => {
    const pnl = ts.map((x) => x.net ?? 0);
    const wins = pnl.filter((x) => x > 0), losses = pnl.filter((x) => x < 0);
    const sum = (a: number[]) => a.reduce((s, x) => s + x, 0);
    const bars = ts.map((x) => x.bars).filter((x): x is number => x != null);
    const pcts = ts.map((x) => x.pct).filter((x): x is number => x != null);
    const n = ts.length;
    const tw = sum(wins), tl = sum(losses);
    return {
      trades: n, wins: wins.length, losses: losses.length, pnl: sum(pnl),
      pct_pnl: pcts.length ? (pcts.reduce((p, x) => p * (1 + x / 100), 1) - 1) * 100 : null,
      avg_pnl: n ? sum(pnl) / n : null, total_wins: tw, total_losses: tl,
      avg_win: wins.length ? tw / wins.length : null, avg_loss: losses.length ? tl / losses.length : null,
      max_win: wins.length ? Math.max(...wins) : null, max_loss: losses.length ? Math.min(...losses) : null,
      num_bars: bars.length ? sum(bars) : null, avg_duration: bars.length ? sum(bars) / bars.length : null,
      profit_factor: tl < 0 ? tw / -tl : null,
      pct_winning: n ? (wins.length / n) * 100 : null, pct_losing: n ? (losses.length / n) * 100 : null,
      max_return: pcts.length ? Math.max(...pcts) : null, min_return: pcts.length ? Math.min(...pcts) : null,
      total_costs: sum(ts.map((x) => x.costs ?? 0)),
    };
  };
  return { long: one(trades.filter((x) => x.side === "LONG")), short: one(trades.filter((x) => x.side === "SHORT")), total: one(trades) };
}

/** Drawdown in % (≤ 0) of an equity curve, and the largest one with its start / trough / recovery indexes. */
export function drawdownOf(equity: (number | null)[]) {
  const dd: (number | null)[] = [];
  let peak = -Infinity, peakAt = -1, max = 0, start = -1, trough = -1;
  equity.forEach((x, i) => {
    if (x == null || !Number.isFinite(x)) { dd.push(null); return; }
    if (x >= peak) { peak = x; peakAt = i; }
    const d = peak > 0 ? (x / peak - 1) * 100 : 0;
    dd.push(d);
    if (d < max) { max = d; start = peakAt; trough = i; }
  });
  let recover: number | null = null;
  if (trough >= 0) {
    const level = equity[start]!;
    for (let i = trough + 1; i < equity.length; i++) if (equity[i] != null && equity[i]! >= level) { recover = i; break; }
  }
  return { dd, max, start, trough, recover };
}

// ------------------------------------------------------------------------------------------------ studies (bottom pane)

export function smaOf(x: (number | null)[], n: number): (number | null)[] {
  const out: (number | null)[] = [];
  let sum = 0, cnt = 0;
  const q: (number | null)[] = [];
  for (const v of x) {
    q.push(v);
    if (v != null) { sum += v; cnt++; }
    if (q.length > n) { const o = q.shift(); if (o != null) { sum -= o; cnt--; } }
    out.push(q.length === n && cnt === n ? sum / n : null);
  }
  return out;
}

/** % change of the n-bar average over `roc` bars. */
export function rocOfMa(close: (number | null)[], n: number, roc: number): (number | null)[] {
  const ma = smaOf(close, n);
  return ma.map((m, i) => {
    const p = i >= roc ? ma[i - roc] : null;
    return m == null || p == null || p === 0 ? null : (m / p - 1) * 100;
  });
}

/** Annualised rolling volatility (% p.a.) of log returns over `n` bars (63 = 3 months); `perYear` 252 daily, 52 weekly. */
export function rollingVol(close: (number | null)[], n = 63, perYear = 252): (number | null)[] {
  const r: (number | null)[] = close.map((c, i) => (i && c != null && close[i - 1] != null && c > 0 && close[i - 1]! > 0 ? Math.log(c / close[i - 1]!) : null));
  return r.map((_, i) => {
    if (i < n) return null;
    const w = r.slice(i - n + 1, i + 1);
    if (w.some((x) => x == null)) return null;
    const m = (w as number[]).reduce((s, x) => s + x, 0) / n;
    const v = (w as number[]).reduce((s, x) => s + (x - m) ** 2, 0) / (n - 1);
    return Math.sqrt(v * perYear) * 100;
  });
}

/** Wilder RSI. */
export function rsiOf(close: (number | null)[], n = 14): (number | null)[] {
  const out: (number | null)[] = close.map(() => null);
  let g = 0, l = 0, seen = 0;
  for (let i = 1; i < close.length; i++) {
    const a = close[i], b = close[i - 1];
    if (a == null || b == null) continue;
    const ch = a - b, up = Math.max(ch, 0), dn = Math.max(-ch, 0);
    seen++;
    if (seen <= n) { g += up / n; l += dn / n; if (seen < n) continue; }
    else { g = (g * (n - 1) + up) / n; l = (l * (n - 1) + dn) / n; }
    out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l);
  }
  return out;
}

/** Values aligned to `dates` from a worker series: { dates, values }, [{ time|date, value }] or plain values already aligned. */
export function alignSeries(dates: string[], s: unknown): (number | null)[] {
  const idx = new Map(dates.map((d, i) => [d, i]));
  const out: (number | null)[] = dates.map(() => null);
  const put = (d: unknown, v: unknown) => {
    const i = idx.get(String(d).slice(0, 10));
    if (i !== undefined && typeof v === "number" && Number.isFinite(v)) out[i] = v;
  };
  if (Array.isArray(s)) {
    if (s.length && typeof s[0] === "object" && s[0] !== null) for (const p of s as any[]) put(p.time ?? p.date ?? p.t, p.value ?? p.v ?? p.close);
    else if (s.length === dates.length) return (s as unknown[]).map((v) => (typeof v === "number" && Number.isFinite(v) ? v : null));
  } else if (s && typeof s === "object") {
    const o = s as Record<string, any>;
    const vals = o.values ?? o.data ?? o.value ?? o.pct ?? o.pnl;
    if (Array.isArray(o.dates) && Array.isArray(vals)) o.dates.forEach((d: unknown, i: number) => put(d, vals[i]));
    else if (Array.isArray(vals)) return alignSeries(dates, vals);
  }
  return out;
}

/** Named series from `{ name: series }` or `[{ id, label|name|ticker, ... }]` (benchmarks, overlays, sub-panels):
 *  `id` is the key ("BH", "roc_ma"), `name` what a legend shows. */
export function namedSeries(x: unknown): { id: string; name: string; data: unknown; raw: Record<string, any> }[] {
  if (Array.isArray(x)) return x.filter((o) => o && typeof o === "object").map((o: any, i) => {
    const id = String(o.id ?? o.ticker ?? o.name ?? o.label ?? `#${i + 1}`);
    return { id, name: String(o.label ?? o.name ?? o.ticker ?? id), data: o, raw: o };
  });
  if (x && typeof x === "object") return Object.entries(x as Record<string, unknown>).map(([k, v]) => ({ id: k, name: k, data: v, raw: (v && typeof v === "object" && !Array.isArray(v) ? v : {}) as Record<string, any> }));
  return [];
}

// ------------------------------------------------------------------------------------------------ scatter (optimisation)

export interface Axis { id: string; label: Bi; keys: string[]; scale?: number; better: "low" | "high"; abs?: boolean }

/** X axes of the scatter (risk / activity: lower is better) and Y axes (reward: higher is better). `keys` are tried
 *  in order on the point and on point.metrics / point.stats; `scale` converts a fraction key to % (applies to keys
 *  without "_pct"). */
export const X_AXES: Axis[] = [
  { id: "max_dd", label: ["Queda máx. %", "Max DD %"], keys: ["max_dd_pct", "max_drawdown_pct", "max_dd", "max_drawdown", "mdd"], scale: 100, better: "low", abs: true },
  { id: "vol", label: ["Vol. anual %", "Ann. Vol %"], keys: ["ann_vol_pct", "vol_pct", "ann_vol", "vol", "volatility"], scale: 100, better: "low", abs: true },
  { id: "trades", label: ["Operações", "Trades"], keys: ["trades", "num_trades", "n_trades"], better: "low" },
  { id: "avg_duration", label: ["Duração média", "Avg Duration"], keys: ["avg_duration", "avg_bars", "avg_hold"], better: "low" },
];
export const Y_AXES: Axis[] = [
  { id: "total_return", label: ["Retorno total %", "Total Return %"], keys: ["total_return_pct", "return_pct", "total_return", "total"], scale: 100, better: "high" },
  { id: "sharpe", label: ["Sharpe", "Sharpe"], keys: ["sharpe", "sharpe_ratio"], better: "high" },
  { id: "sortino", label: ["Sortino", "Sortino"], keys: ["sortino", "sortino_ratio"], better: "high" },
  { id: "cagr", label: ["CAGR %", "CAGR %"], keys: ["cagr_pct", "cagr"], scale: 100, better: "high" },
  { id: "calmar", label: ["Calmar", "Calmar"], keys: ["calmar", "calmar_ratio"], better: "high" },
  { id: "pnl", label: ["L&P", "P&L"], keys: ["pnl", "net_pnl", "total_pnl"], better: "high" },
];
export const axisById = (id: string): Axis | undefined => [...X_AXES, ...Y_AXES].find((a) => a.id === id);

/** A point's value on an axis (null when the point has none). */
export function axisValue(p: unknown, a: Axis): number | null {
  if (!p || typeof p !== "object") return null;
  const o = p as Record<string, any>;
  for (const src of [o, o.metrics, o.stats, o.summary]) {
    if (!src || typeof src !== "object") continue;
    for (const k of a.keys) {
      const v = pick(src, k);
      if (v == null) continue;
      const scaled = a.scale && !k.endsWith("_pct") ? v * a.scale : v;
      return a.abs ? Math.abs(scaled) : scaled;
    }
  }
  return null;
}

/** Indexes of the efficient points (none better on both axes), ordered along X; ties on X keep the best Y. */
export function paretoFrontier(pts: { x: number; y: number }[], xBetter: "low" | "high" = "low", yBetter: "low" | "high" = "high"): number[] {
  const sx = xBetter === "low" ? 1 : -1, sy = yBetter === "high" ? 1 : -1;
  const order = pts.map((_, i) => i).filter((i) => Number.isFinite(pts[i].x) && Number.isFinite(pts[i].y))
    .sort((a, b) => sx * (pts[a].x - pts[b].x) || sy * (pts[b].y - pts[a].y));
  const out: number[] = [];
  let best = -Infinity;
  for (const i of order) {
    const y = sy * pts[i].y;
    if (y > best) { out.push(i); best = y; }
  }
  return out;
}

/** Linear map of [d0, d1] onto [r0, r1] (a zero-width domain maps to the middle). */
export function linScale(d0: number, d1: number, r0: number, r1: number) {
  const span = d1 - d0;
  return (v: number) => (span === 0 ? (r0 + r1) / 2 : r0 + ((v - d0) / span) * (r1 - r0));
}

/** Min and max of the finite values, padded by `pad` × range on each side (a single value gets ±1 or ±10%). */
export function extent(vals: (number | null | undefined)[], pad = 0.05): [number, number] {
  const f = vals.filter((x): x is number => typeof x === "number" && Number.isFinite(x));
  if (!f.length) return [0, 1];
  let lo = Math.min(...f), hi = Math.max(...f);
  if (lo === hi) { const d = Math.abs(lo) * 0.1 || 1; lo -= d; hi += d; }
  const p = (hi - lo) * pad;
  return [lo - p, hi + p];
}

/** About `count` round tick values covering [lo, hi] (steps of 1, 2, 2.5 or 5 × 10^k). */
export function niceTicks(lo: number, hi: number, count = 5): number[] {
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [];
  if (lo > hi) [lo, hi] = [hi, lo];
  if (lo === hi) return [lo];
  const raw = (hi - lo) / Math.max(1, count);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.round(v / step) * step === 0 ? 0 : +(v.toPrecision(12)));
  return out;
}

/** The best `n` points by `y` (high first, or low first when the axis prefers low). */
export function topPoints<T>(pts: T[], y: Axis, n = 10): { p: T; v: number }[] {
  return pts.map((p) => ({ p, v: axisValue(p, y) })).filter((x): x is { p: T; v: number } => x.v != null)
    .sort((a, b) => (y.better === "high" ? b.v - a.v : a.v - b.v)).slice(0, n);
}

/** "fast 20 · slow 100" — what an optimiser point changed (its params, else its rules). */
export function paramsText(p: Record<string, any>, lang: Lang = "en"): string {
  if (p.params && typeof p.params === "object") return Object.entries(p.params).map(([k, v]) => `${k} ${v}`).join(" · ");
  if (Array.isArray(p.rules)) return p.rules.map((r: unknown, i: number) => normalizeRule(r, i)).filter(Boolean).map((r: BtRule | null) => ruleText(r!, lang)).join(" · ");
  return p.label ?? p.id ?? "";
}

// ------------------------------------------------------------------------------------------------ Monte Carlo

export interface Fan { x: number[]; p5: number[]; p25: number[]; p50: number[]; p75: number[]; p95: number[] }

/** The fan of the Monte Carlo block: { fan | bands | percentiles: { p5..p95: [...], step_labels|steps? } }; null without it. */
export function mcFan(mc: any): Fan | null {
  const b = mc?.bands ?? mc?.fan ?? mc?.percentiles ?? mc?.paths_pct;
  if (!b || typeof b !== "object") return null;
  const get = (k: string) => (Array.isArray(b[k]) ? b[k] : Array.isArray(b[k.toUpperCase()]) ? b[k.toUpperCase()] : null) as number[] | null;
  const p5 = get("p5"), p25 = get("p25"), p50 = get("p50"), p75 = get("p75"), p95 = get("p95");
  if (!p5 || !p50 || !p95) return null;
  const n = Math.min(p5.length, p50.length, p95.length);
  if (n < 2) return null;
  const steps = Array.isArray(b.step_labels) ? b.step_labels : Array.isArray(b.steps) ? b.steps : null;
  const xs: number[] = steps && steps.length >= n ? steps.slice(0, n) : Array.from({ length: n }, (_, i) => i);
  return { x: xs, p5: p5.slice(0, n), p25: (p25 ?? p5).slice(0, n), p50: p50.slice(0, n), p75: (p75 ?? p95).slice(0, n), p95: p95.slice(0, n) };
}

/** A histogram of `vals` in `bins` equal bins: { edges (bins + 1), counts }. */
export function histogramOf(vals: number[], bins = 30): { edges: number[]; counts: number[] } {
  const f = vals.filter((x) => Number.isFinite(x));
  if (!f.length) return { edges: [0, 1], counts: [0] };
  let lo = Math.min(...f), hi = Math.max(...f);
  if (lo === hi) { lo -= 0.5; hi += 0.5; }
  const w = (hi - lo) / bins;
  const counts = new Array(bins).fill(0);
  for (const x of f) counts[Math.min(bins - 1, Math.floor((x - lo) / w))]++;
  return { edges: Array.from({ length: bins + 1 }, (_, i) => lo + i * w), counts };
}

/** A histogram from the worker ({ edges, counts }) or from raw samples. */
export function mcHist(mc: any, ...keys: string[]): { edges: number[]; counts: number[] } | null {
  for (const k of keys) {
    const h = mc?.[k];
    if (h && Array.isArray(h.edges) && Array.isArray(h.counts) && h.edges.length === h.counts.length + 1) return h;
    if (Array.isArray(h) && h.length && typeof h[0] === "number") return histogramOf(h);
  }
  return null;
}

/** A probability from the worker as a fraction (accepts 0–1 or a 0–100 "_pct" key). */
export function mcProb(mc: any, ...keys: string[]): number | null {
  for (const k of keys) {
    const v = pick(mc, k);
    if (v != null) return k.endsWith("_pct") || v > 1 ? v / 100 : v;
  }
  return null;
}

// ------------------------------------------------------------------------------------------------ chart helpers

/** Bars from the worker ([{ date|time, open, high, low, close, volume }]) → sorted, de-duplicated, ISO dates. */
export function normalizeBars(raw: unknown): { time: string; open: number; high: number; low: number; close: number }[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: { time: string; open: number; high: number; low: number; close: number }[] = [];
  for (const b of raw as any[]) {
    const tm = String(b?.time ?? b?.date ?? b?.t ?? "").slice(0, 10);
    const c = Number(b?.close ?? b?.c);
    if (!ISO.test(tm) || !Number.isFinite(c) || seen.has(tm)) continue;
    seen.add(tm);
    const o = Number(b?.open ?? b?.o), h = Number(b?.high ?? b?.h), l = Number(b?.low ?? b?.l);
    out.push({ time: tm, open: Number.isFinite(o) ? o : c, high: Number.isFinite(h) ? h : c, low: Number.isFinite(l) ? l : c, close: c });
  }
  return out.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
}

export interface Signal { time: string; kind: "entry" | "exit"; side: "LONG" | "SHORT"; price: number | null; text: string }

/** Trade markers from the worker, else derived from the trades (entry + exit of each). */
export function signalsOf(markers: unknown, trades: BtTrade[]): Signal[] {
  const out: Signal[] = [];
  if (Array.isArray(markers) && markers.length) {
    for (const m of markers as any[]) {
      const time = String(m?.time ?? m?.date ?? "").slice(0, 10);
      if (!ISO.test(time)) continue;
      const kind = /exit|close|sell_to_close|cover/i.test(String(m?.kind ?? m?.type ?? m?.action ?? "")) ? "exit" : "entry";
      const sd = m?.side ?? m?.direction;
      const side = (typeof sd === "number" ? sd < 0 : /^s/i.test(String(sd ?? ""))) ? "SHORT" : "LONG";
      out.push({ time, kind, side, price: pick(m, "price", "px"), text: String(m?.text ?? m?.label ?? "") });
    }
  } else {
    for (const tr of trades) {
      if (ISO.test(tr.entryDate.slice(0, 10))) out.push({ time: tr.entryDate.slice(0, 10), kind: "entry", side: tr.side, price: tr.entryPx, text: `#${tr.n}` });
      if (tr.exitDate && !tr.open && ISO.test(tr.exitDate.slice(0, 10))) out.push({ time: tr.exitDate.slice(0, 10), kind: "exit", side: tr.side, price: tr.exitPx, text: `#${tr.n}` });
    }
  }
  return out.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
}

/** Logical index window that frames a trade with `pad` bars on each side (for the Trade Table → Chart focus). */
export function tradeWindow(dates: string[], entry: string, exit: string | null, pad = 20): { from: number; to: number } | null {
  if (!dates.length) return null;
  const at = (d: string) => { let i = dates.findIndex((x) => x >= d); if (i < 0) i = dates.length - 1; return i; };
  const a = at(entry.slice(0, 10)), b = exit ? at(exit.slice(0, 10)) : dates.length - 1;
  return { from: Math.max(0, Math.min(a, b) - pad), to: Math.min(dates.length - 1, Math.max(a, b) + pad) };
}
