// ALTD without the DOM: labels and notes in the UI language, the tab named in the tails, the quarters kept by a KPI
// range, the transposed fiscal table (columns grouped by fiscal year), difference colours, the KPI statistics (same
// definitions as altd_model.kpi_stats, over the quarters in view) and their cards, the provider → metric tree built from
// the catalog and the trend's gaps, trend windows, period labels (the inflection look-back columns too), sparkline
// scaling, the next report's source, the mapping editor's template and validation and the manual value parser. No
// imports, so node runs tests/altd.test.ts on it directly (no enum / namespace: --experimental-strip-types only erases
// types).

export type N = number | null;
export type Lang = "pt" | "en";
export type Tone = "up" | "down" | "";

// ------------------------------------------------------------------ values and labels

/** A finite number, or null (the worker sends null for missing, never 0; anything else is treated as missing). */
export const fin = (x: unknown): N => (typeof x === "number" && Number.isFinite(x) ? x : null);

/** A label as the worker sends it — [pt, en], {pt, en} or a plain string — in the UI language; `fallback` otherwise. */
export function lbl(x: unknown, lang: Lang, fallback = ""): string {
  if (typeof x === "string") return x.trim() ? x : fallback;
  if (typeof x === "number" && Number.isFinite(x)) return String(x);
  let pt: unknown, en: unknown;
  if (Array.isArray(x)) [pt, en] = x;
  else if (x && typeof x === "object") ({ pt, en } = x as { pt?: unknown; en?: unknown });
  else return fallback;
  const first = lang === "en" ? en : pt, other = lang === "en" ? pt : en;
  if (typeof first === "string" && first.trim()) return first;
  if (typeof other === "string" && other.trim()) return other;
  return fallback;
}

/** The notes of an answer ([{pt, en}] or strings) in the UI language, blanks and repeats dropped. */
export function notesOf(list: unknown, lang: Lang): string[] {
  if (!Array.isArray(list)) return [];
  const out: string[] = [];
  for (const n of list) {
    const s = lbl(n, lang).trim();
    if (s && !out.includes(s)) out.push(s);
  }
  return out;
}

/** True when an answer (or one of its rows, up to three levels down) is marked synthetic (the DEMO feed). */
export function anySynthetic(x: unknown, depth = 0): boolean {
  if (!x || typeof x !== "object" || depth > 3) return false;
  if (Array.isArray(x)) return x.some((y) => anySynthetic(y, depth + 1));
  const o = x as Record<string, unknown>;
  if (o.synthetic === true) return true;
  return Object.values(o).some((y) => y && typeof y === "object" && anySynthetic(y, depth + 1));
}

/** lightweight-charts hands formatters a string, a business day {year, month, day} or a UTC timestamp: as YYYY-MM-DD. */
export function isoOf(time: unknown): string {
  if (typeof time === "string") return time.slice(0, 10);
  if (typeof time === "number" && Number.isFinite(time)) return new Date(time * 1000).toISOString().slice(0, 10);
  if (time && typeof time === "object") {
    const b = time as { year?: number; month?: number; day?: number };
    if (b.year && b.month && b.day) return `${b.year}-${String(b.month).padStart(2, "0")}-${String(b.day).padStart(2, "0")}`;
  }
  return "";
}

// ------------------------------------------------------------------ number formats (Intl with the UI language)

const fmtr = new Map<string, Intl.NumberFormat>();
function nf(lang: Lang, d: number): Intl.NumberFormat {
  const k = `${lang}|${d}`;
  let f = fmtr.get(k);
  if (!f) fmtr.set(k, (f = new Intl.NumberFormat(lang === "en" ? "en-US" : "pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d })));
  return f;
}
const DASH = "—";
/** Number with `d` decimals; "—" when missing. */
export const fmtNum = (x: unknown, d: number, lang: Lang): string => (fin(x) == null ? DASH : nf(lang, d).format(x as number));
/** A ratio as a percentage (0.152 → "15.2%"); `signed` puts "+" in front of positives. */
export function fmtPct(x: unknown, d: number, lang: Lang, signed = false): string {
  const v = fin(x);
  if (v == null) return DASH;
  const s = nf(lang, d).format(v * 100);
  return `${signed && v > 0 && !/^0[.,]?0*$/.test(s) ? "+" : ""}${s}%`;
}
/** A difference of two growth rates in percentage points (0.0123 → "+1.23 pp" / "+1,23 p.p."). */
export function fmtPp(x: unknown, d: number, lang: Lang, signed = true): string {
  const v = fin(x);
  if (v == null) return DASH;
  const s = nf(lang, d).format(v * 100);
  return `${signed && v > 0 && !/^0[.,]?0*$/.test(s) ? "+" : ""}${s} ${lang === "en" ? "pp" : "p.p."}`;
}
/** A ratio ×100 with no unit (0.152 → "15.2", −0.0372 → "-3.7"): the axis of a chart whose panes plot % and p.p. —
 *  lightweight-charts formats every price scale with the one chart-wide localization.priceFormatter (makeChart always
 *  sets one), so a unit there would be wrong on one of the panes; the panes' labels carry the units. */
export const fmtX100 = (x: unknown, d: number, lang: Lang): string => (fin(x) == null ? DASH : nf(lang, d).format((x as number) * 100));
/** Compact large numbers: K/M/B/T (en) or mil/mi/bi/tri (pt). */
export function fmtBig(x: unknown, d: number, lang: Lang): string {
  const v = fin(x);
  if (v == null) return DASH;
  const units = lang === "en" ? ["", "K", "M", "B", "T"] : ["", " mil", " mi", " bi", " tri"];
  let i = 0, a = Math.abs(v);
  while (a >= 1000 && i < units.length - 1) { a /= 1000; i++; }
  return `${v < 0 ? "-" : ""}${nf(lang, i === 0 ? 0 : d).format(a)}${units[i]}`;
}
const CUR: Record<string, string> = { usd: "US$", brl: "R$", eur: "€", gbp: "£" };
/** A KPI value in its unit: money compact with its symbol, "pct" as a percentage of a ratio, counts whole. */
export function fmtValue(x: unknown, unit: string | null | undefined, lang: Lang): string {
  const u = (unit ?? "").toLowerCase();
  if (fin(x) == null) return DASH;
  if (u === "pct" || u === "ratio") return fmtPct(x, 1, lang);
  if (CUR[u]) return `${CUR[u]} ${fmtBig(x, 2, lang)}`;
  if (u === "count") return fmtNum(x, 0, lang);
  return Math.abs(x as number) >= 1e4 ? fmtBig(x, 2, lang) : fmtNum(x, 2, lang);
}

// ------------------------------------------------------------------ tabs

export const TABS = ["OV", "QTD", "KPI", "TREND", "INFL"] as const;
/** The tab a tail names ("WING US ALTD KPI"), or null (then the page tabs reopen the last one). */
export function tabOf(tails: string[]): number | null {
  const tk = tails.map((x) => x.toUpperCase());
  const i = TABS.findIndex((k) => tk.includes(k));
  return i < 0 ? null : i;
}

// ------------------------------------------------------------------ KPI Correlation: ranges and the fiscal table

export const KPI_RANGES = ["2Y", "3Y", "5Y", "MAX"] as const;
export type KpiRange = (typeof KPI_RANGES)[number];
/** Quarters shown by each range (MAX: all of them). */
export const RANGE_QUARTERS: Record<KpiRange, number | null> = { "2Y": 8, "3Y": 12, "5Y": 20, MAX: null };
/** Years of history asked of the worker. 2Y / 3Y / 5Y share one answer, so a quarter's out-of-sample estimate does not
 *  change with the window; MAX asks for more. */
export const fetchYears = (r: KpiRange): number => (r === "MAX" ? 10 : 5);

export interface KpiRow {
  label?: string | null; fy?: number | string | null; fq?: number | string | null; start?: string | null; end?: string | null;
  report_date?: string | null; reported?: N; estimate_raw?: N; estimate_adj?: N; method?: string | null; consensus?: N;
  difference?: N; coverage?: N; open?: boolean | null; flags?: unknown[] | null; manual?: boolean | null;
}

/** The periods of a /kpi answer with its open quarter in them (once, by end date), ascending by end. */
export function withOpen<T extends KpiRow>(periods: T[] | null | undefined, open: T | null | undefined): T[] {
  const rows = (Array.isArray(periods) ? periods : []).filter((p) => p && typeof p === "object");
  if (open && typeof open === "object" && !rows.some((p) => p.open || (open.end && p.end === open.end))) rows.push({ ...open, open: true });
  return rows.slice().sort((a, b) => String(a.end ?? "").localeCompare(String(b.end ?? "")));
}

/** The periods a range shows: the last n closed quarters and whatever follows them (the open quarter). */
export function windowPeriods<T extends KpiRow>(periods: T[], r: KpiRange): T[] {
  const n = RANGE_QUARTERS[r];
  if (n == null) return periods.slice();
  const closed = periods.map((p, i) => (p.open ? -1 : i)).filter((i) => i >= 0);
  return closed.length > n ? periods.slice(closed[closed.length - n]) : periods.slice();
}

/** The estimate the screen compares: adjusted (falling back to raw, as altd_model.adjust does) or raw. */
export const estOf = (r: KpiRow, adj: boolean): N => (adj ? fin(r.estimate_adj) ?? fin(r.estimate_raw) : fin(r.estimate_raw));
/** Estimate − reported: the worker's when sent, else computed. */
export function diffOf(r: KpiRow, adj: boolean): N {
  const d = fin(r.difference);
  if (d != null) return d;
  const e = estOf(r, adj), rep = fin(r.reported);
  return e != null && rep != null ? e - rep : null;
}

const LABEL_RX = /^\s*(?:FY)?\s*(\d{4})\s*[- ]?\s*[QT]([1-4])\s*$/i;
/** Fiscal year of a period: its fy, else the year of a "2026 Q3" label, else the year of its end. */
export function fyOf(r: KpiRow): string {
  if (r.fy != null && String(r.fy).trim()) return String(r.fy);
  const m = LABEL_RX.exec(r.label ?? "");
  if (m) return m[1];
  return (r.end ?? "").slice(0, 4) || "—";
}
/** Fiscal quarter (1-4) of a period, or null. */
export function fqOf(r: KpiRow): number | null {
  const q = Number(r.fq);
  if (Number.isInteger(q) && q >= 1 && q <= 4) return q;
  const m = LABEL_RX.exec(r.label ?? "");
  return m ? Number(m[2]) : null;
}
/** "2026 Q3" (en, as in the worker's labels) or "3T26" (pt); the worker's label when the quarter is unknown. */
export function fiscalText(r: KpiRow, lang: Lang): string {
  const q = fqOf(r), y = fyOf(r);
  if (q == null || !/^\d{4}$/.test(y)) return r.label ?? (r.end ?? DASH);
  return lang === "en" ? `${y} Q${q}` : `${q}T${y.slice(2)}`;
}
/** A period the worker sends as a fiscal label ("2026 Q1"), a date or a period object: fiscal quarters as fiscalText
 *  writes them ("1T26" in pt, never the worker's English label), dates through `day`, other labels as they came. */
export function periodText(p: unknown, lang: Lang, day: (iso: string) => string): string {
  if (typeof p === "string") return /^\d{4}-\d{2}-\d{2}/.test(p) ? day(p) : fiscalText({ label: p }, lang);
  if (p && typeof p === "object") return fiscalText(p as KpiRow, lang);
  return DASH;
}

export interface FyGroup { fy: string; span: number }
/** Header groups of the transposed table: consecutive periods of one fiscal year. */
export function fyGroups(rows: KpiRow[]): FyGroup[] {
  const out: FyGroup[] = [];
  for (const r of rows) {
    const fy = fyOf(r), last = out[out.length - 1];
    if (last && last.fy === fy) last.span++;
    else out.push({ fy, span: 1 });
  }
  return out;
}

export interface KpiCol { label: string; fy: string; q: string; end: string | null; report: string | null; open: boolean; manual: boolean; flags: string[]; method: string | null }
export interface KpiTable { groups: FyGroup[]; cols: KpiCol[]; estimate: N[]; reported: N[]; difference: N[]; consensus: N[]; coverage: N[] }
/** The fiscal table transposed: one column per period (grouped by fiscal year), one array per row. */
export function kpiTable(rows: KpiRow[], adj: boolean, lang: Lang): KpiTable {
  return {
    groups: fyGroups(rows),
    cols: rows.map((r) => {
      const q = fqOf(r);
      return { label: fiscalText(r, lang), fy: fyOf(r), q: q == null ? (r.label ?? DASH) : `${lang === "en" ? "Q" : "T"}${q}`, end: r.end ?? null,
        report: r.report_date ?? null, open: !!r.open, manual: !!r.manual, method: r.method ?? null,
        flags: (Array.isArray(r.flags) ? r.flags : []).map((f) => (typeof f === "string" ? f : lbl(f, lang))).filter(Boolean) };
    }),
    estimate: rows.map((r) => estOf(r, adj)),
    reported: rows.map((r) => fin(r.reported)),
    difference: rows.map((r) => diffOf(r, adj)),
    consensus: rows.map((r) => fin(r.consensus)),
    coverage: rows.map((r) => fin(r.coverage)),
  };
}

/** Colour of a difference (estimate − reported): "up" above, "down" below, "" for none or zero. */
export const diffTone = (x: unknown): Tone => {
  const v = fin(x);
  return v == null || v === 0 ? "" : v > 0 ? "up" : "down";
};

// ------------------------------------------------------------------ KPI statistics (altd_model.kpi_stats, client side)

export interface KpiStats {
  n: number; corr: N; r2: N; mae: N; rmse: N; bias: N;
  direction_hit: N; n_direction: number; direction_hits: number;
  consensus_n: number; consensus_hit: N; consensus_hits: number; consensus_pairs: number; consensus_mae: N; est_mae_cons: N;
}

const mean = (xs: number[]): N => (xs.length ? xs.reduce((s, x) => s + x, 0) / xs.length : null);

/** Pearson correlation over the pairs where both values exist; null below 3 pairs or without variance. */
export function pearson(xs: unknown[], ys: unknown[]): N {
  const ps: [number, number][] = [];
  for (let i = 0; i < Math.min(xs.length, ys.length); i++) {
    const a = fin(xs[i]), b = fin(ys[i]);
    if (a != null && b != null) ps.push([a, b]);
  }
  if (ps.length < 3) return null;
  const mx = mean(ps.map((p) => p[0]))!, my = mean(ps.map((p) => p[1]))!;
  let sxy = 0, sxx = 0, syy = 0;
  for (const [a, b] of ps) { sxy += (a - mx) * (b - my); sxx += (a - mx) ** 2; syy += (b - my) ** 2; }
  return sxx > 0 && syy > 0 ? sxy / Math.sqrt(sxx * syy) : null;
}

/** The statistics of the quarters in view, as altd_model.kpi_stats defines them: over the indices where reported and
 *  the estimate exist — n, correlation, R² (= corr²), MAE, RMSE, bias (mean estimate − reported); direction hit = share
 *  of consecutive quarters where the estimate and the reported value moved the same way (ties excluded); with a
 *  consensus: the share of quarters where the estimate fell on the reported side of the consensus (ties excluded), the
 *  consensus MAE and the estimate's MAE over the same quarters. Missing → null, never 0. */
export function kpiStats(reported: unknown[], est: unknown[], consensus: unknown[] | null = null): KpiStats {
  const len = Math.min(reported.length, est.length);
  const R = (i: number) => fin(reported[i]), E = (i: number) => fin(est[i]), C = (i: number) => (consensus ? fin(consensus[i]) : null);
  const both: number[] = [];
  for (let i = 0; i < len; i++) if (R(i) != null && E(i) != null) both.push(i);
  const err = both.map((i) => E(i)! - R(i)!);
  const corr = pearson(both.map(E), both.map(R));
  let hits = 0, nd = 0;
  for (let i = 1; i < len; i++) {
    if (R(i) == null || E(i) == null || R(i - 1) == null || E(i - 1) == null) continue;
    const de = E(i)! - E(i - 1)!, dr = R(i)! - R(i - 1)!;
    if (de === 0 || dr === 0) continue;
    nd++;
    if (Math.sign(de) === Math.sign(dr)) hits++;
  }
  const tri = both.filter((i) => C(i) != null);
  let ch = 0, cp = 0;
  for (const i of tri) {
    const se = Math.sign(E(i)! - C(i)!), sr = Math.sign(R(i)! - C(i)!);
    if (se === 0 || sr === 0) continue;
    cp++;
    if (se === sr) ch++;
  }
  const mse = mean(err.map((e) => e * e));
  return {
    n: both.length, corr, r2: corr == null ? null : corr * corr,
    mae: mean(err.map(Math.abs)), rmse: mse == null ? null : Math.sqrt(mse), bias: mean(err),
    direction_hit: nd ? hits / nd : null, n_direction: nd, direction_hits: hits,
    consensus_n: tri.length, consensus_hit: cp ? ch / cp : null, consensus_hits: ch, consensus_pairs: cp,
    consensus_mae: mean(tri.map((i) => Math.abs(C(i)! - R(i)!))), est_mae_cons: mean(tri.map((i) => Math.abs(E(i)! - R(i)!))),
  };
}

export interface StatCard { key: string; label: string; value: string; sub: string; tone: Tone; title: string }
const pick = (lang: Lang, pt: string, en: string) => (lang === "en" ? en : pt);
/** The statistics as cards (label, value, a line under it, tone and an explanation), in the UI language. */
export function statCards(s: KpiStats, lang: Lang): StatCard[] {
  const L = (pt: string, en: string) => pick(lang, pt, en);
  const strength = (c: N) => (c == null ? "" : Math.abs(c) >= 0.7 ? L("forte", "strong") : Math.abs(c) >= 0.4 ? L("moderada", "moderate") : L("fraca", "weak"));
  const hitTone = (x: N): Tone => (x == null ? "" : x > 0.5 ? "up" : x < 0.5 ? "down" : "");
  const better = s.est_mae_cons != null && s.consensus_mae != null ? (s.est_mae_cons < s.consensus_mae ? "up" : s.est_mae_cons > s.consensus_mae ? "down" : "") : "";
  return [
    { key: "n", label: L("Trimestres", "Quarters"), value: String(s.n), tone: "",
      sub: s.n ? L(`${s.n_direction} pares de direção`, `${s.n_direction} direction pairs`) : L("sem pares reportado × estimativa", "no reported × estimate pairs"),
      title: L("Trimestres na janela com valor reportado e estimativa (fora da amostra).", "Quarters in view with both a reported value and an estimate (out of sample).") },
    { key: "corr", label: L("Correlação", "Correlation"), value: fmtNum(s.corr, 2, lang), sub: strength(s.corr),
      tone: s.corr == null ? "" : s.corr >= 0.7 ? "up" : s.corr < 0.3 ? "down" : "",
      title: L("Correlação de Pearson entre a estimativa e o KPI reportado (crescimento a/a).", "Pearson correlation of the estimate with the reported KPI (y/y growth).") },
    { key: "r2", label: "R²", value: fmtNum(s.r2, 2, lang), tone: "",
      sub: s.r2 == null ? "" : L(`${fmtPct(s.r2, 0, lang)} da variância`, `${fmtPct(s.r2, 0, lang)} of the variance`),
      title: L("Correlação ao quadrado: parte da variação do KPI que a estimativa acompanha.", "Correlation squared: the share of the KPI's variation the estimate tracks.") },
    { key: "mae", label: L("Erro médio (MAE)", "Mean abs. error"), value: fmtPp(s.mae, 2, lang, false), tone: "",
      sub: s.bias == null ? "" : L(`viés ${fmtPp(s.bias, 2, lang)}`, `bias ${fmtPp(s.bias, 2, lang)}`),
      title: L("Média de |estimativa − reportado|; viés = média de estimativa − reportado (positivo: estimativa acima).",
               "Mean of |estimate − reported|; bias = mean of estimate − reported (positive: the estimate runs high).") },
    { key: "dir", label: L("Acerto de direção", "Direction hit"), value: fmtPct(s.direction_hit, 0, lang), tone: hitTone(s.direction_hit),
      sub: s.n_direction ? `${s.direction_hits}/${s.n_direction}` : "",
      title: L("Parte dos trimestres em que a estimativa e o KPI andaram no mesmo sentido em relação ao trimestre anterior (empates fora).",
               "Share of quarters where the estimate and the KPI moved the same way from the quarter before (ties excluded).") },
    { key: "beat", label: L("Acerto vs consenso", "Beat-the-consensus hit"), value: fmtPct(s.consensus_hit, 0, lang), tone: hitTone(s.consensus_hit),
      sub: s.consensus_n
        ? L(`MAE consenso ${fmtPp(s.consensus_mae, 2, lang, false)} · estimativa ${fmtPp(s.est_mae_cons, 2, lang, false)} (${s.consensus_n})`,
            `consensus MAE ${fmtPp(s.consensus_mae, 2, lang, false)} · estimate ${fmtPp(s.est_mae_cons, 2, lang, false)} (${s.consensus_n})`)
        : L("sem consenso nesses trimestres", "no consensus in these quarters"),
      title: L("Parte dos trimestres em que a estimativa ficou do mesmo lado do consenso que o valor reportado (empates fora); compara o MAE do consenso com o da estimativa nos mesmos trimestres.",
               "Share of quarters where the estimate sat on the same side of the consensus as the reported value (ties excluded); compares the consensus MAE with the estimate's over the same quarters.")
        + (better ? ` ${better === "up" ? L("A estimativa errou menos que o consenso.", "The estimate missed by less than the consensus.") : L("O consenso errou menos que a estimativa.", "The consensus missed by less than the estimate.")}` : "") },
  ];
}

// ------------------------------------------------------------------ Trend Analysis: catalog tree, selection, windows

export interface CatMetric { id: string; label?: unknown; kind?: string; freq?: string; unit?: string; basis?: string; history?: string; invert?: boolean }
export interface CatProvider { id: string; label?: unknown; note?: unknown; metrics?: CatMetric[] | null }
/** A gap of the trend answer: a whole metric, or (breakout by brand) one brand's line of it. */
export interface Unavail { metric: string; reason?: unknown; brand?: unknown }
export interface DatasetLite { metric: string; provider?: string; status?: string; note?: unknown; first?: string | null; last?: string | null }
export interface TreeItem { id: string; label: string; provider: string; disabled: boolean; reason: string; checked: boolean; history: string }
export interface TreeGroup { id: string; label: string; note: string; items: TreeItem[]; state: "all" | "some" | "none" }

/** The provider → metric check-box tree. A metric is disabled (with its reason) when the trend answer lists it as
 *  unavailable or the overview has no mapping for it; a provider is checked when every enabled metric under it is. */
export function metricTree(providers: CatProvider[] | null | undefined, selected: readonly string[], unavailable: Unavail[] | null | undefined,
                           datasets: DatasetLite[] | null | undefined, lang: Lang): TreeGroup[] {
  const why = new Map<string, string>();
  for (const d of datasets ?? []) {  // a source error is not structural: the metric stays selectable (the trend retries)
    if (d && d.status === "no_mapping" && d.metric) why.set(d.metric, lbl(d.note, lang) || pick(lang, "sem mapeamento para esta empresa", "no mapping for this company"));
  }
  for (const u of unavailable ?? []) if (u && u.metric) why.set(u.metric, lbl(u.reason, lang) || pick(lang, "indisponível", "unavailable"));
  const out: TreeGroup[] = [];
  for (const p of providers ?? []) {
    const ms = (p?.metrics ?? []).filter((m) => m && m.id);
    if (!ms.length) continue;
    const items = ms.map((m): TreeItem => {
      const reason = why.get(m.id) ?? "";
      return { id: m.id, label: lbl(m.label, lang, m.id), provider: p.id, disabled: !!reason, reason, checked: !reason && selected.includes(m.id), history: m.history ?? "" };
    });
    const on = items.filter((x) => !x.disabled);
    const n = on.filter((x) => x.checked).length;
    out.push({ id: p.id, label: lbl(p.label, lang, p.id), note: lbl(p.note, lang), items, state: on.length && n === on.length ? "all" : n ? "some" : "none" });
  }
  return out;
}

/** The trend gaps that make a whole metric unavailable (what metricTree disables): the company-wide ones, and a brand's
 *  own gap only when no brand has a line of that metric. A brand without the source (KFC without an iOS app) must not
 *  grey out, untick and lock a metric whose other brands' lines are drawn. A line without a value in the window still
 *  counts: the source is mapped, the window is what is empty (shortHistories says so). */
export function metricGaps(unavailable: readonly Unavail[] | null | undefined, series: readonly { metric?: unknown }[] | null | undefined): Unavail[] {
  const lines = new Set((series ?? []).filter((s) => s && typeof s.metric === "string").map((s) => s.metric));
  return (unavailable ?? []).filter((u) => u && typeof u.metric === "string" && !(u.brand != null && lines.has(u.metric)));
}

/** The selection with `id` switched. */
export const toggleMetric = (sel: readonly string[], id: string): string[] => (sel.includes(id) ? sel.filter((x) => x !== id) : [...sel, id]);
/** A provider's box: all its enabled metrics off when it was fully checked, else all of them on. */
export function toggleGroup(g: TreeGroup, sel: readonly string[]): string[] {
  const ids = g.items.filter((x) => !x.disabled).map((x) => x.id);
  return g.state === "all" ? sel.filter((x) => !ids.includes(x)) : [...sel, ...ids.filter((x) => !sel.includes(x))];
}
/** The selection without metrics the tree does not offer or has disabled. */
export function pruneSelection(sel: readonly string[], tree: TreeGroup[]): string[] {
  const ok = new Set(tree.flatMap((g) => g.items.filter((x) => !x.disabled).map((x) => x.id)));
  return sel.filter((x, i) => ok.has(x) && sel.indexOf(x) === i);
}
/** First selection: up to `max` datasets with data (ok, then stale, then capturing), in the overview's order. */
export function defaultMetrics(datasets: DatasetLite[] | null | undefined, max = 3): string[] {
  const rank = (s?: string) => (s === "ok" ? 0 : s === "stale" ? 1 : s === "capturing" ? 2 : 9);
  return (datasets ?? []).filter((d) => d && d.metric && rank(d.status) < 9)
    .map((d, i) => ({ d, i })).sort((a, b) => rank(a.d.status) - rank(b.d.status) || a.i - b.i)
    .slice(0, max).map((x) => x.d.metric);
}

export const TREND_RANGES = ["6M", "1Y", "3Y", "5Y", "MAX"] as const;
export type TrendRange = (typeof TREND_RANGES)[number];
const RANGE_MONTHS: Record<TrendRange, number | null> = { "6M": 6, "1Y": 12, "3Y": 36, "5Y": 60, MAX: null };

/** `iso` moved by `months` (UTC; the day is kept or clamped to the month's last day). */
export function shiftMonths(iso: string, months: number): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  const total = Number(m[1]) * 12 + Number(m[2]) - 1 + months;
  const y = Math.floor(total / 12), mo = total - y * 12 + 1;
  const last = new Date(Date.UTC(y, mo, 0)).getUTCDate();
  return `${String(y).padStart(4, "0")}-${String(mo).padStart(2, "0")}-${String(Math.min(Number(m[3]), last)).padStart(2, "0")}`;
}
/** The dates a trend range asks for, ending at `end` (MAX: no start). */
export const trendWindow = (r: TrendRange, end: string): { start: string | null; end: string } =>
  ({ start: RANGE_MONTHS[r] == null ? null : shiftMonths(end, -(RANGE_MONTHS[r] as number)), end });

export type Period = "D" | "W" | "M" | "Q";
const MON = {
  pt: ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
  en: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
};
/** A point's label by its period: D a day, W the week ending that day, M the month, Q the calendar quarter. */
export function periodLabel(iso: string | null | undefined, period: string, lang: Lang): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  if (!m) return DASH;
  const [, y, mm, dd] = m;
  const day = lang === "en" ? `${y}-${mm}-${dd}` : `${dd}/${mm}/${y}`;
  if (period === "M") return lang === "en" ? `${MON.en[Number(mm) - 1]} ${y}` : `${MON.pt[Number(mm) - 1]}/${y}`;
  if (period === "Q") return lang === "en" ? `${Math.ceil(Number(mm) / 3)}Q${y.slice(2)}` : `${Math.ceil(Number(mm) / 3)}T${y.slice(2)}`;
  if (period === "W") return lang === "en" ? `w/e ${day}` : `sem. até ${day}`;
  return day;
}

/** The frequency an /inflection row's dates are in: its own `freq` (a monthly signal stays monthly when the page asks
 *  for weeks), else the page's period. */
export const rowFreq = (freq: unknown, period: string): string => (freq === "D" || freq === "W" || freq === "M" || freq === "Q" ? freq : period);
/** The inflection table's look-back columns. /inflection's yoy_3 / yoy_6 are each row's y/y about 3 and 6 MONTHS
 *  before its last point on the row's own frequency (13 / 26 weekly points, 3 / 6 monthly, 1 / 2 quarterly), on the
 *  weekly page as on the monthly one, so the header names months in both. */
export const lagText = (months: number, lang: Lang): string => (lang === "en" ? `~${months} months ago` : `há ~${months} meses`);
/** A look-back cell's tooltip: the period of the point read (the row's ref_3 / ref_6), when the worker names it. */
export function lagTitle(ref: unknown, freq: string, lang: Lang): string | undefined {
  if (typeof ref !== "string" || !/^\d{4}-\d{2}-\d{2}/.test(ref)) return undefined;
  return `${lang === "en" ? "y/y of" : "a/a de"} ${periodLabel(ref, freq, lang)}`;
}

/** A line's points for lightweight-charts: valid YYYY-MM-DD dates only, ascending and unique (a repeated date keeps its
 *  last value), missing values kept as gaps (no `value`). */
export function linePoints(dates: unknown, values: unknown): { time: string; value?: number }[] {
  const ds = Array.isArray(dates) ? dates : [], vs = Array.isArray(values) ? values : [];
  const m = new Map<string, N>();
  ds.forEach((d, i) => { if (typeof d === "string" && /^\d{4}-\d{2}-\d{2}/.test(d)) m.set(d.slice(0, 10), fin(vs[i])); });
  return [...m.keys()].sort().map((time) => {
    const value = m.get(time);
    return value == null ? { time } : { time, value };
  });
}

/** The id of a KPI / metric the worker sends as a plain id or as an object with one; "" otherwise. */
export function idOf(x: unknown): string {
  if (typeof x === "string") return x;
  if (x && typeof x === "object" && typeof (x as { id?: unknown }).id === "string") return (x as { id: string }).id;
  return "";
}

/** The last non-missing point of a line. */
export function lastPoint(dates: readonly string[], values: readonly unknown[]): { date: string; value: number } | null {
  for (let i = Math.min(dates.length, values.length) - 1; i >= 0; i--) {
    const v = fin(values[i]);
    if (v != null) return { date: dates[i], value: v };
  }
  return null;
}

/** Days between two ISO dates (b − a). */
export const daysBetween = (a: string, b: string): number => Math.round((Date.parse(`${b.slice(0, 10)}T00:00:00Z`) - Date.parse(`${a.slice(0, 10)}T00:00:00Z`)) / 864e5);

export interface ShortHistory { metric: string; kind: "capturing" | "short" | "empty"; since: string | null }
/** Selected metrics whose history does not fill the window: "capturing" (the overview says the history starts when
 *  capture started), "short" (the first value comes more than 45 days after the window's start) or "empty" (a line
 *  with no value in the window). Each with the date its data starts. */
export function shortHistories(selected: readonly string[], datasets: DatasetLite[] | null | undefined,
                               series: { metric: string; dates?: string[] | null; values?: unknown[] | null }[] | null | undefined,
                               start: string | null): ShortHistory[] {
  const out: ShortHistory[] = [];
  for (const id of selected) {
    const d = (datasets ?? []).find((x) => x && x.metric === id);
    const ss = (series ?? []).filter((s) => s && s.metric === id);
    const first = ss.map((s) => (s.dates ?? []).find((_, i) => fin(s.values?.[i]) != null) ?? null)
      .filter((x): x is string => !!x).sort()[0] ?? null;
    if (d?.status === "capturing") out.push({ metric: id, kind: "capturing", since: d.first ?? first });
    else if (ss.length && !first) out.push({ metric: id, kind: "empty", since: d?.first ?? null });
    else if (start && first && daysBetween(start, first) > 45) out.push({ metric: id, kind: "short", since: first });
  }
  return out;
}

// ------------------------------------------------------------------ chips, sparklines, QTD

/** Kit badge class and label of a dataset status. */
export function statusChip(status: string | null | undefined): { cls: string; label: [string, string] } {
  switch (status) {
    case "ok": return { cls: "ok", label: ["ok", "ok"] };
    case "capturing": return { cls: "info", label: ["capturando", "capturing"] };
    case "no_mapping": return { cls: "", label: ["sem mapeamento", "no mapping"] };
    case "error": return { cls: "error", label: ["erro", "error"] };
    case "stale": return { cls: "warn", label: ["desatualizado", "stale"] };
    default: return { cls: "", label: [status || "—", status || "—"] };
  }
}
/** Kit tone and label of an inflection state. */
export function stateChip(state: string | null | undefined): { tone: Tone; label: [string, string] } {
  if (state === "accelerating") return { tone: "up", label: ["acelerando", "accelerating"] };
  if (state === "decelerating") return { tone: "down", label: ["desacelerando", "decelerating"] };
  if (state === "stable") return { tone: "", label: ["estável", "stable"] };
  return { tone: "", label: ["—", "—"] };
}

/** The values of a dataset's sparkline: numbers or [date, value] points. */
export function sparkValues(spark: unknown): N[] {
  if (!Array.isArray(spark)) return [];
  return spark.map((p) => (Array.isArray(p) ? fin(p[1]) : fin(p)));
}
/** Sparkline coordinates in a w × h box: x by position (gaps keep their place), y over the values' range with `pad` px
 *  of margin; `zero` is the y of 0 when the line crosses it (y/y lines), else null. Fewer than 2 values: no points. */
export function sparkScale(values: readonly unknown[], w: number, h: number, pad = 2): { pts: [number, number][]; zero: number | null } {
  const idx = values.map((x, i) => [i, fin(x)] as const).filter((p): p is readonly [number, number] => p[1] != null);
  if (idx.length < 2) return { pts: [], zero: null };
  const vs = idx.map((p) => p[1]);
  const min = Math.min(...vs), max = Math.max(...vs), span = max - min || 1;
  const n = Math.max(1, values.length - 1);
  const y = (v: number) => h - pad - ((v - min) / span) * (h - 2 * pad);
  const r2 = (x: number) => Math.round(x * 100) / 100;
  return { pts: idx.map(([i, v]) => [r2(pad + (i / n) * (w - 2 * pad)), r2(y(v))]), zero: min < 0 && max > 0 ? r2(y(0)) : null };
}

/** Quarter progress: elapsed and total days and the elapsed share, from the /qtd quarter. */
export function quarterProgress(q: { start?: string | null; end?: string | null; elapsed_days?: unknown; total_days?: unknown; through?: string | null } | null | undefined,
                                today: string): { elapsed: number | null; total: number | null; share: N; through: N } {
  if (!q) return { elapsed: null, total: null, share: null, through: null };
  const total = fin(q.total_days) ?? (q.start && q.end ? daysBetween(q.start, q.end) + 1 : null);
  const elapsed = fin(q.elapsed_days) ?? (q.start && total != null ? Math.max(0, Math.min(total, daysBetween(q.start, today) + 1)) : null);
  const thr = q.start && q.through && total ? Math.max(0, Math.min(1, (daysBetween(q.start, q.through) + 1) / total)) : null;
  return { elapsed, total, share: elapsed != null && total ? Math.max(0, Math.min(1, elapsed / total)) : null, through: thr };
}

/** The next report's source in words, with a tooltip. "estimate" (what altd._next_report sends) is the quarter's end
 *  plus the median lag between quarter end and report over the last reported quarters (`basis_days`); any other token
 *  (a provider's name) as it came. */
export function reportSource(src: unknown, basisDays: unknown, lang: Lang): { text: string; title: string } {
  const s = typeof src === "string" ? src.trim() : "";
  if (!s) return { text: "", title: "" };
  if (s !== "estimate") return { text: s, title: pick(lang, `Fonte: ${s}`, `Source: ${s}`) };
  const n = fin(basisDays);
  const days = n != null && n >= 0 ? Math.round(n) : null;
  return {
    text: days == null ? pick(lang, "pela defasagem mediana", "from the median lag") : pick(lang, `pela defasagem mediana (${days} dias)`, `from the median lag (${days} days)`),
    title: pick(lang, `Data estimada: fim do trimestre + a defasagem mediana${days == null ? "" : ` de ${days} dias`} entre o fim do trimestre e a divulgação nos últimos trimestres divulgados.`,
                `Estimated date: the quarter's end + the median lag${days == null ? "" : ` of ${days} days`} between quarter end and report over the last reported quarters.`),
  };
}

/** A value that reads as a growth rate (a decimal under ±500 %), not money: decides whether a consensus can sit on a
 *  y/y chart. */
export const isRate = (x: unknown): boolean => fin(x) != null && Math.abs(x as number) < 5;

const WEEKDAY = {
  pt: ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"],
  en: ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
};
/** The fiscal rule of altd_truth.infer_fiscal_rule in words: calendar quarters, month ends, the last weekday of the
 *  quarter's month or the weekday nearest a day (weekday 0 = Monday). */
export function ruleText(rule: unknown, lang: Lang): string {
  if (!rule || typeof rule !== "object") return DASH;
  const r = rule as { type?: unknown; months?: unknown; weekday?: unknown; anchor_day?: unknown };
  const months = (Array.isArray(r.months) ? r.months : []).map(Number).filter((m) => Number.isInteger(m) && m >= 1 && m <= 12);
  const ms = months.length ? months.map((m) => MON[lang][m - 1]).join("/") : "?";
  const wd = Number(r.weekday);
  const known = r.weekday != null && Number.isInteger(wd) && wd >= 0 && wd <= 6;
  const day = known ? WEEKDAY[lang][wd] : "?";
  const anchor = Number(r.anchor_day);
  // Weekday rules fix the fiscal YEAR end (on the year-end month, the last of `months`); the quarters are 13 weeks
  // each from the previous year end, so they do not end on that weekday rule in the other months.
  const yearEnd = months.length ? MON[lang][months[months.length - 1] - 1] : "?";
  const masc = known && wd >= 5;  // sábado, domingo
  switch (r.type) {
    case "calendar": return pick(lang, "trimestres do calendário", "calendar quarters");
    case "month_end": return pick(lang, `fim do mês (${ms})`, `month end (${ms})`);
    case "last_weekday":
      return pick(lang, `ano fiscal até ${masc ? "o último" : "a última"} ${day} de ${yearEnd}, trimestres de 13 semanas`,
                  `year ends on the last ${day} of ${yearEnd}, 13-week quarters`);
    case "nearest_weekday": {
      const a = Number.isInteger(anchor) && anchor >= 1 && anchor <= 31 ? String(anchor) : "?";
      return pick(lang, `ano fiscal até ${masc ? "o" : "a"} ${day} mais ${masc ? "próximo" : "próxima"} de ${a}/${yearEnd}, trimestres de 13 semanas`,
                  `year ends on the ${day} nearest ${yearEnd} ${a}, 13-week quarters`);
    }
    default: return typeof r.type === "string" && r.type ? r.type : DASH;
  }
}

// ------------------------------------------------------------------ dialogs: mapping JSON and manual values

const LIST_KEYS = ["kpis", "spend", "domains"];
const TEXT_KEYS = ["name", "country", "currency", "sector"];
const KNOWN = new Set([...LIST_KEYS, ...TEXT_KEYS, "cik", "fiscal", "atp", "wiki", "trends", "apps", "brands", "notes", "label", "id", "sec", "custom"]);
/** The mapping as the editor shows it: without the marks the worker adds (custom, sec). */
export function editableMapping(m: unknown): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (!m || typeof m !== "object" || Array.isArray(m)) return out;
  for (const [k, x] of Object.entries(m)) if (k !== "custom" && k !== "sec") out[k] = x;
  return out;
}
/** Where the mapping editor starts. A mapped company (curated or yours) starts from its mapping. An unmapped one — the
 *  overview sends it a stub with only country and currency — starts from the entity template of docs/altd.md §7: the
 *  source lists to fill in, apps.cc set from the country (BR → br, otherwise us) so that a mapping saved without
 *  touching it captures and reads the same app storefront. `template`: nothing to save until the text changes.
 *  The template leaves "spend" out: the worker reads a "spend" list, even an empty one, as the user's own choice of
 *  category panels (altd._build_category), so `spend: []` saved with any other edit switched off the automatic panels
 *  (spend.for_ticker) the company had; the other lists read as absent while empty. A stub that names its panels keeps
 *  them. */
export function mappingDraft(ov: { name?: unknown; country?: unknown; currency?: unknown; mapped?: unknown; custom_mapping?: unknown; mapping?: unknown }):
  { mapping: Record<string, unknown>; template: boolean } {
  const cur = editableMapping(ov.mapping);
  if (Object.keys(cur).length && !(ov.mapped === false && ov.custom_mapping !== true)) return { mapping: cur, template: false };
  const text = (x: unknown) => (typeof x === "string" && x.trim() ? x.trim() : null);
  const name = text(ov.name), country = text(cur.country) ?? text(ov.country), currency = text(cur.currency) ?? text(ov.currency);
  const blank = { ...(name ? { name } : {}), ...(country ? { country } : {}), ...(currency ? { currency } : {}),
    kpis: [], atp: [], domains: [], wiki: {}, trends: [], apps: { ios: [], android: [], cc: [country?.toUpperCase() === "BR" ? "br" : "us"] } };
  return { mapping: { ...blank, ...cur }, template: true };
}
const FISCAL_TYPES = ["calendar", "month_end", "last_weekday", "nearest_weekday"];

/** Checks the mapping editor's JSON (the entity shape of docs/altd.md §7). `null` (or an empty text) resets the
 *  security to the curated mapping. Unknown keys are kept with a warning; wrong types are errors. */
export function validateMapping(text: string, lang: Lang):
  { ok: true; mapping: Record<string, unknown> | null; warnings: string[] } | { ok: false; errors: string[]; warnings: string[] } {
  const L = (pt: string, en: string) => pick(lang, pt, en);
  const src = text.trim();
  if (!src || src === "null") return { ok: true, mapping: null, warnings: [] };
  let obj: unknown;
  try { obj = JSON.parse(src); } catch (e) {
    return { ok: false, errors: [`${L("JSON inválido", "Invalid JSON")}: ${(e as Error).message}`], warnings: [] };
  }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return { ok: false, errors: [L("O mapeamento deve ser um objeto JSON { … }.", "The mapping must be a JSON object { … }.")], warnings: [] };
  const errors: string[] = [], warnings: string[] = [];
  const isStr = (x: unknown) => typeof x === "string" && x.trim() !== "";
  const strList = (x: unknown) => Array.isArray(x) && x.every(isStr);
  const check = (o: Record<string, unknown>, at: string, brand: boolean) => {
    const k = (key: string) => (at ? `${at}.${key}` : key);
    for (const key of Object.keys(o)) if (!KNOWN.has(key)) warnings.push(L(`chave desconhecida "${k(key)}" (mantida)`, `unknown key "${k(key)}" (kept)`));
    for (const key of TEXT_KEYS) if (key in o && o[key] != null && typeof o[key] !== "string") errors.push(L(`"${k(key)}" deve ser texto`, `"${k(key)}" must be text`));
    if ("cik" in o && o.cik != null && !/^\d{1,10}$/.test(String(o.cik))) errors.push(L(`"${k("cik")}" deve ter só dígitos`, `"${k("cik")}" must be digits only`));
    for (const key of LIST_KEYS) if (key in o && !strList(o[key])) errors.push(L(`"${k(key)}" deve ser uma lista de textos`, `"${k(key)}" must be a list of strings`));
    if ("fiscal" in o && o.fiscal != null) {
      const f = o.fiscal as Record<string, unknown>;
      if (typeof f !== "object" || Array.isArray(f) || !FISCAL_TYPES.includes(String(f.type))) {
        errors.push(L(`"${k("fiscal")}.type" deve ser ${FISCAL_TYPES.join(" | ")}`, `"${k("fiscal")}.type" must be ${FISCAL_TYPES.join(" | ")}`));
      }
    }
    if ("atp" in o && !(Array.isArray(o.atp) && o.atp.every((x) => x && typeof x === "object" && isStr((x as Record<string, unknown>).spider)))) {
      errors.push(L(`"${k("atp")}" deve ser uma lista de { "spider": … }`, `"${k("atp")}" must be a list of { "spider": … }`));
    }
    if ("wiki" in o && !(o.wiki && typeof o.wiki === "object" && !Array.isArray(o.wiki) && Object.values(o.wiki).every(isStr))) {
      errors.push(L(`"${k("wiki")}" deve ser { "en": artigo, "pt": artigo }`, `"${k("wiki")}" must be { "en": article, "pt": article }`));
    }
    if ("trends" in o && !(Array.isArray(o.trends) && o.trends.every((x) => x && typeof x === "object" && isStr((x as Record<string, unknown>).term)))) {
      errors.push(L(`"${k("trends")}" deve ser uma lista de { "term": …, "geo": … }`, `"${k("trends")}" must be a list of { "term": …, "geo": … }`));
    }
    if ("apps" in o) {
      const a = o.apps as Record<string, unknown>;
      const okApps = a && typeof a === "object" && !Array.isArray(a)
        && (!("ios" in a) || (Array.isArray(a.ios) && a.ios.every((x) => isStr(x) || typeof x === "number")))
        && (!("android" in a) || strList(a.android)) && (!("cc" in a) || strList(a.cc));
      if (!okApps) errors.push(L(`"${k("apps")}" deve ser { "ios": [ids], "android": [pacotes], "cc": [países] }`, `"${k("apps")}" must be { "ios": [ids], "android": [packages], "cc": [countries] }`));
    }
    if ("notes" in o && !(Array.isArray(o.notes) && o.notes.every((x) => isStr(x) || (x && typeof x === "object")))) {
      errors.push(L(`"${k("notes")}" deve ser uma lista de { "pt", "en" }`, `"${k("notes")}" must be a list of { "pt", "en" }`));
    }
    if ("brands" in o) {
      if (brand) errors.push(L(`"${k("brands")}" não pode ficar dentro de uma marca`, `"${k("brands")}" cannot sit inside a brand`));
      else if (!Array.isArray(o.brands)) errors.push(L(`"${k("brands")}" deve ser uma lista`, `"${k("brands")}" must be a list`));
      else o.brands.forEach((b, i) => {
        const at2 = k(`brands[${i}]`);
        if (!b || typeof b !== "object" || Array.isArray(b)) { errors.push(L(`"${at2}" deve ser um objeto`, `"${at2}" must be an object`)); return; }
        const bo = b as Record<string, unknown>;
        if (!isStr(bo.id)) errors.push(L(`"${at2}.id" é obrigatório`, `"${at2}.id" is required`));
        if (!lbl(bo.label, lang)) errors.push(L(`"${at2}.label" é obrigatório`, `"${at2}.label" is required`));
        check(bo, at2, true);
      });
    }
  };
  check(obj as Record<string, unknown>, "", false);
  return errors.length ? { ok: false, errors, warnings } : { ok: true, mapping: obj as Record<string, unknown>, warnings };
}

/** A value typed in the manual-entry dialog: "5,2" / "5.2" / "-1.5%" / "1.2B" / "350 mi" / "1.234.567,89". A
 *  separator that appears once is the decimal one; repeated, it groups thousands; with both, the last is the decimal.
 *  unit "pct" reads a percentage and returns the decimal (5.2 → 0.052). Null when it is not a number. */
export function parseValue(text: string, unit?: string | null): N {
  let s = (text ?? "").trim().replace(/\s+/g, "").replace(/[−–]/g, "-");
  if (!s) return null;
  s = s.replace(/%$/, "");
  let mult = 1;
  const suf = /(k|m|b|t|mil|mi|bi|tri|mm|bn)$/i.exec(s);
  if (suf) {
    mult = ({ k: 1e3, mil: 1e3, m: 1e6, mi: 1e6, mm: 1e6, b: 1e9, bi: 1e9, bn: 1e9, t: 1e12, tri: 1e12 } as Record<string, number>)[suf[1].toLowerCase()];
    s = s.slice(0, -suf[1].length);
  }
  s = s.replace(/^(?:US\$|R\$|\$|€|£)/i, "");
  const dots = (s.match(/\./g) ?? []).length, commas = (s.match(/,/g) ?? []).length;
  if (dots && commas) {
    const dec = s.lastIndexOf(".") > s.lastIndexOf(",") ? "." : ",";
    s = s.split(dec === "." ? "," : ".").join("").replace(",", ".");
  } else if (commas) s = commas === 1 ? s.replace(",", ".") : s.split(",").join("");
  else if (dots > 1) s = s.split(".").join("");
  if (!/^-?(\d+\.?\d*|\.\d+)$/.test(s)) return null;
  const v = (Number(s) * mult) / ((unit ?? "").toLowerCase() === "pct" ? 100 : 1);
  return Number.isFinite(v) ? Number(v.toPrecision(12)) : null;   // 5.2 / 100 is 0.052, not 0.052000000000000005
}
