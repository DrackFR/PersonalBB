// SMF without the DOM (smf.ts draws it): command tails, labels as the worker sends them ([pt, en], {pt, en} or text),
// the heatmap's diverging colour buckets, the product mix as 100 % columns (unclassified and ambiguous sign-ups
// included), column-map suggestions for a feed import, period and month labels, the hygiene lightweight-charts needs
// (ascending, unique ISO dates) and what an aggregates feed can show. No imports, so node runs tests/smf.test.ts on it
// directly (no enum / namespace: --experimental-strip-types only erases types).

export type Lang = "pt" | "en";
export type N = number | null;
/** A chart point: [YYYY-MM-DD, value]; null = a gap. */
export type Pt = [string, number | null];

const isNum = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const own = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);

// ---------------------------------------------------------------- tails

export const TABS = ["PANELS", "FEEDS", "OBSERVED", "MIX", "COHORTS"] as const;
export type Tab = (typeof TABS)[number];
export const REGIONS = ["US", "BR"] as const;
export type Region = (typeof REGIONS)[number];

/** Words that open a tab ("SMF MIX", "SMF OBS", "SMF COORTES"). */
const TAB_WORDS: Record<string, Tab> = {
  PANELS: "PANELS", PANEL: "PANELS", PAINEIS: "PANELS", FEEDS: "FEEDS", FEED: "FEEDS", OBSERVED: "OBSERVED", OBS: "OBSERVED",
  OBSERVADO: "OBSERVED", MIX: "MIX", PRODUCT: "MIX", PMIX: "MIX", COHORTS: "COHORTS", COHORT: "COHORTS", COORTES: "COHORTS",
};

export interface Opts { tab: Tab | null; region: Region | null }

/** Tails arrive upper-cased from the command line (and as written by toTails through v.retail): the first tab word and
 *  the first region word count; anything else is ignored. */
export function parseTails(tails: readonly string[]): Opts {
  const up = tails.map((x) => String(x).toUpperCase());
  const word = up.find((x) => own(TAB_WORDS, x));
  const region = (REGIONS as readonly string[]).find((r) => up.includes(r)) as Region | undefined;
  return { tab: word ? TAB_WORDS[word] : null, region: region ?? null };
}

/** The tails that reopen a tab; the region only where it matters (Panels). */
export function toTails(o: { tab: Tab; region?: Region | null }): string[] {
  return [o.tab, ...(o.tab === "PANELS" && o.region ? [o.region] : [])];
}

export const isTab = (x: unknown): x is Tab => typeof x === "string" && (TABS as readonly string[]).includes(x);
export const isRegion = (x: unknown): x is Region => typeof x === "string" && (REGIONS as readonly string[]).includes(x);

// ---------------------------------------------------------------- labels and notes

/** A label as the worker sends it — [pt, en], {pt, en} or plain text — in the UI language; "" for nothing. */
export function labelOf(x: unknown, lang: Lang): string {
  if (x == null) return "";
  if (typeof x === "string") return x;
  if (typeof x === "number" || typeof x === "boolean") return String(x);
  if (Array.isArray(x)) {
    const v = lang === "en" ? x[1] ?? x[0] : x[0] ?? x[1];
    return v == null ? "" : String(v);
  }
  if (typeof x === "object") {
    const o = x as Record<string, unknown>;
    const v = lang === "en" ? o.en ?? o.pt ?? o.label : o.pt ?? o.en ?? o.label;
    return v == null ? "" : labelOf(v, lang);
  }
  return String(x);
}

/** Route notes ([{pt, en}], strings, or one note) as distinct, non-empty lines in the UI language. */
export function notesOf(notes: unknown, lang: Lang): string[] {
  if (notes == null) return [];
  const list = Array.isArray(notes) ? notes : [notes];
  const out: string[] = [];
  for (const n of list) {
    const s = labelOf(n, lang).trim();
    if (s && !out.includes(s)) out.push(s);
  }
  return out;
}

// ---------------------------------------------------------------- heatmap

export const HEAT_STEPS = 4;
const NICE = [0.01, 0.02, 0.03, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3, 0.5, 1];

/** The heatmap's colour scale: the 90th percentile of |y/y| (nearest rank, so one outlier does not wash the others
 *  out) rounded up to a readable step (1 %, 2 %, 3 %, 5 %, 8 %, 10 %, 15 %…); 5 % when there is nothing to measure. */
export function heatScale(values: readonly unknown[]): number {
  const a = values.filter(isNum).map(Math.abs).sort((x, y) => x - y);
  if (!a.length) return 0.05;
  const p = a[Math.max(0, Math.ceil(0.9 * a.length) - 1)];
  return NICE.find((s) => s >= p - 1e-12) ?? NICE[NICE.length - 1];
}

/** A y/y on the diverging scale: −steps … +steps; 0 (neutral) within ±scale / (2·steps) of zero; beyond the scale the
 *  last bucket; null when missing. Bucket k > 0 covers (scale·(k−1)/steps, scale·k/steps]. */
export function heatBucket(v: unknown, scale: number, steps = HEAT_STEPS): number | null {
  if (!isNum(v)) return null;
  const s = scale > 0 ? scale : 0.05;
  const a = Math.abs(v);
  if (a < s / (2 * steps)) return 0;
  const b = Math.min(steps, Math.max(1, Math.ceil((a / s) * steps - 1e-9)));
  return v > 0 ? b : -b;
}

/** Each bucket's range for the legend, from −steps to +steps: lo / hi as decimals (±Infinity at the ends). */
export function heatRanges(scale: number, steps = HEAT_STEPS): { b: number; lo: number; hi: number }[] {
  const s = scale > 0 ? scale : 0.05, z = s / (2 * steps);
  const pos = (b: number) => ({ lo: b === 1 ? z : (s * (b - 1)) / steps, hi: b === steps ? Infinity : (s * b) / steps });
  const out: { b: number; lo: number; hi: number }[] = [];
  for (let b = -steps; b <= steps; b++) {
    if (b === 0) out.push({ b, lo: -z, hi: z });
    else if (b > 0) out.push({ b, ...pos(b) });
    else { const p = pos(-b); out.push({ b, lo: -p.hi, hi: -p.lo }); }
  }
  return out;
}

/** The latest y/y of a heatmap row: its `latest` (a number, or {value}) or else the last y/y it has. */
export function latestOf(row: { latest?: unknown; yoy?: readonly unknown[] | null }): number | null {
  const l = row.latest;
  if (isNum(l)) return l;
  if (l && typeof l === "object" && isNum((l as { value?: unknown }).value)) return (l as { value: number }).value;
  const ys = row.yoy ?? [];
  for (let i = ys.length - 1; i >= 0; i--) if (isNum(ys[i])) return ys[i] as number;
  return null;
}

// ---------------------------------------------------------------- 100 % stacks (product mix)

/** 100 % stacked columns: each part's share (0–100) of its column's positive total. A negative value counts as
 *  nothing (0); a missing one stays null; a column with no positive value is all null. */
export function stack100(parts: readonly (readonly unknown[])[], n: number): (number | null)[][] {
  const pos = (x: unknown) => (isNum(x) && x > 0 ? x : 0);
  const tot = Array.from({ length: n }, (_, i) => parts.reduce((s, p) => s + pos(p[i]), 0));
  return parts.map((p) => tot.map((sum, i) => (sum > 0 && isNum(p[i]) ? (pos(p[i]) / sum) * 100 : null)));
}

export interface MixIn {
  plans?: readonly { plan?: unknown; shares?: readonly unknown[] | null; n?: readonly unknown[] | null }[] | null;
  unclassified?: readonly unknown[] | null;
  ambiguous?: readonly unknown[] | null;
  n_new?: readonly unknown[] | null;
}
export type MixKind = "plan" | "ambiguous" | "unclassified";
export interface MixPart { key: string; kind: MixKind; pct: (number | null)[]; n: (number | null)[] }

/** The product mix as 100 % columns: the plans in their order, then "ambiguous" and "unclassified" (drawn in neutral
 *  tones), only when they ever hold anything. Plan values are their shares, or their counts when no share is given.
 *  Unclassified / ambiguous counts (> 1) beside plan shares become shares of n_new; plan shares that sum to 1 on their
 *  own (shares of the classified sign-ups only) are scaled to what the unclassified and ambiguous ones leave. Each
 *  part's n is its count when given, else its share of n_new (rounded). Plan keys are their labels in `lang`. */
export function mixStack(d: MixIn, len: number, lang: Lang = "en"): MixPart[] {
  const at = (a: readonly unknown[] | null | undefined, i: number): number | null => (isNum(a?.[i]) ? (a![i] as number) : null);
  const plans = (d.plans ?? []).filter((p) => p && typeof p === "object");
  const byShare = plans.some((p) => Array.isArray(p.shares) && p.shares.some(isNum));
  const planVals = plans.map((p) => Array.from({ length: len }, (_, i) => at(byShare ? p.shares : p.n, i)));
  const nNew = Array.from({ length: len }, (_, i) => at(d.n_new, i));
  const shareMode = byShare && planVals.every((vs) => vs.every((x) => x == null || x <= 1 + 1e-6));
  // unclassified / ambiguous in the plans' unit; their own counts kept for n
  const side = (a: readonly unknown[] | null | undefined) => {
    const raw = Array.from({ length: len }, (_, i) => at(a, i));
    const counts = raw.some((x) => x != null && x > 1 + 1e-6);
    const vals = raw.map((x, i) => {
      if (x == null) return null;
      if (shareMode && counts) return nNew[i] && nNew[i]! > 0 ? x / nNew[i]! : null;
      if (!shareMode && !counts) return nNew[i] != null ? x * nNew[i]! : x;   // shares beside plan counts
      return x;
    });
    return { vals, counts: counts ? raw : null };
  };
  const amb = side(d.ambiguous), unc = side(d.unclassified);
  if (shareMode) {
    for (let i = 0; i < len; i++) {
      const sumP = planVals.reduce((s, vs) => s + (vs[i] ?? 0), 0);
      const other = (amb.vals[i] ?? 0) + (unc.vals[i] ?? 0);
      if (other > 0.005 && other < 1 && Math.abs(sumP - 1) < 0.015) for (const vs of planVals) if (vs[i] != null) vs[i] = vs[i]! * (1 - other);
    }
  }
  const keys = plans.map((p, k) => labelOf(p.plan, lang).trim() || `${lang === "en" ? "Plan" : "Plano"} ${k + 1}`);
  const rows: { key: string; kind: MixKind; vals: (number | null)[]; counts: (number | null)[] | null }[] = plans.map((p, k) => ({
    key: keys[k], kind: "plan", vals: planVals[k],
    counts: Array.isArray(p.n) && p.n.some(isNum) ? Array.from({ length: len }, (_, i) => at(p.n, i)) : null,
  }));
  const some = (vs: (number | null)[]) => vs.some((x) => x != null && x > 0);
  if (some(amb.vals)) rows.push({ key: "ambiguous", kind: "ambiguous", vals: amb.vals, counts: amb.counts });
  if (some(unc.vals)) rows.push({ key: "unclassified", kind: "unclassified", vals: unc.vals, counts: unc.counts });
  const pct = stack100(rows.map((r) => r.vals), len);
  return rows.map((r, k) => ({
    key: r.key, kind: r.kind, pct: pct[k],
    n: Array.from({ length: len }, (_, i) => (r.counts?.[i] != null ? r.counts[i] : pct[k][i] != null && nNew[i] != null ? Math.round((pct[k][i]! / 100) * nNew[i]!) : null)),
  }));
}

// ---------------------------------------------------------------- feed import: canonical fields and column map

export type FeedKind = "txn" | "agg";
/** A canonical field; `required` = needed on its own (NEEDS has the fields that are needed together or as one of a few). */
export interface Canon { field: string; required: boolean; alias: readonly string[] }
const f = (field: string, required: boolean, ...alias: string[]): Canon => ({ field, required, alias });

/** Vendor metrics a panel_agg file may carry as columns of their own (wide format) instead of metric + value. */
export const AGG_METRICS = ["sales", "transactions", "customers", "avg_ticket", "sales_per_customer", "transactions_per_customer",
  "new_customers", "retention", "share_of_wallet"] as const;

/** The canonical import schema (docs/altd.md §8, as smfeeds.py reads it): panel_txn (one row per transaction) and
 *  panel_agg (vendor aggregates, long format or one column per metric). Aliases are normalised header names
 *  (normHeader), strongest first. */
export const CANON: Readonly<Record<FeedKind, readonly Canon[]>> = {
  txn: [
    f("source", false, "vendor", "panel_source", "data_source", "provider", "dataset"),
    f("panel_member_id", true, "member_id", "panelist_id", "panelist", "member", "user_id", "userid", "customer_id", "consumer_id", "account_id", "card_id", "shopper_id", "uid"),
    f("txn_date", true, "transaction_date", "trans_date", "trx_date", "date", "purchase_date", "auth_date", "authorization_date", "swipe_date", "txn_dt", "transaction_dt"),
    f("amount", true, "amt", "txn_amount", "transaction_amount", "trans_amount", "spend", "spend_amount", "purchase_amount", "amount_usd", "amount_brl", "net_amount", "value"),
    f("currency", false, "ccy", "currency_code", "iso_currency", "curr"),
    f("merchant_raw", false, "merchant", "merchant_name", "merchant_description", "raw_merchant", "description", "raw_description", "descriptor", "payee", "memo", "narrative"),
    f("txn_id", false, "transaction_id", "trans_id", "trx_id", "id"),
    f("posted_date", false, "post_date", "posting_date", "settle_date", "settlement_date", "cleared_date"),
    f("merchant_brand", false, "brand", "brand_name", "primary_entity", "clean_merchant", "merchant_clean", "normalized_merchant"),
    f("parent_company", false, "parent", "company", "company_name", "parent_name"),
    f("ticker", false, "symbol", "stock_ticker", "ticker_symbol"),
    f("mcc", false, "merchant_category_code", "mcc_code", "category_code"),
    f("channel", false, "sales_channel", "online_offline", "online_flag"),
    f("card_type", false, "card", "card_kind", "payment_type", "tender", "tender_type"),
    f("member_country", false, "country", "country_code"),
    f("member_state", false, "state", "state_code", "uf", "province"),
    f("member_zip3", false, "zip3", "zip", "zip_code", "postal_code", "postcode", "cep"),
    f("income_band", false, "income", "income_bracket", "income_group", "income_range"),
    f("income_min", false, "income_low", "income_lower"),
    f("income_max", false, "income_high", "income_upper"),
    f("age_band", false, "age", "age_group", "age_bracket", "age_range"),
    f("weight", false, "panel_weight", "projection_weight", "projection_factor", "wgt"),
  ],
  agg: [
    f("source", false, "vendor", "panel_source", "data_source", "provider", "dataset"),
    f("period_type", false, "freq", "frequency", "periodicity", "granularity", "time_unit", "period_freq"),
    f("period_start", false, "start", "start_date", "period", "date", "period_date", "week_start", "month_start", "cube_time", "report_time"),
    f("period_end", false, "end", "end_date", "week_end", "week_ending", "month_end"),
    f("entity_type", false, "level", "entity_level"),
    f("entity_id", false, "merchant_id", "brand_id", "company_id", "symbol_id"),
    f("entity_name", true, "name", "entity", "primary_entity", "merchant", "merchant_name", "brand", "brand_name", "company", "company_name"),
    f("ticker", false, "symbol", "stock_ticker"),
    f("metric", false, "measure", "kpi", "variable", "metric_name"),
    f("value", false, "val", "metric_value", "amount"),
    f("unit", false, "units", "uom"),
    f("currency", false, "ccy", "currency_code"),
    f("income_band", false, "income", "income_bracket", "income_group"),
    f("age_band", false, "age", "age_group", "age_bracket"),
    f("geo_level", false, "geography_level", "geo_type"),
    f("geo_code", false, "geo", "geography", "region", "state", "msa", "dma", "market"),
    f("channel", false, "sales_channel", "online_offline"),
    f("card_type", false, "card", "payment_type", "tender"),
    f("panel_normalized", false, "normalized", "normalised", "is_normalized", "panel_norm"),
    f("as_of", false, "asof", "vintage", "version_date", "delivered_at", "data_as_of"),
    f("sales", false, "spend", "spend_amount", "total_spend", "sales_amount", "observed_sales"),
    f("transactions", false, "trans_count", "txn_count", "transaction_count", "num_transactions", "txns"),
    f("customers", false, "shoppers", "customer_count", "unique_customers", "num_shoppers", "buyers"),
    f("avg_ticket", false, "average_ticket", "spend_per_transaction", "atv", "aov", "avg_transaction_value"),
    f("sales_per_customer", false, "spend_per_shopper", "spend_per_customer"),
    f("transactions_per_customer", false, "transactions_per_shopper", "txn_per_customer"),
    f("new_customers", false, "new_shoppers", "new_customer_count"),
    f("retention", false, "retention_rate", "repeat_rate"),
    f("share_of_wallet", false, "wallet_share", "sow"),
  ],
};

/** What an import needs, as smfeeds.import_feed checks it: each need is met by one of its alternatives (fields that
 *  all have a column) or, for `manifest`, by that manifest option. The labels are the worker's. */
export interface Need { label: string; any: readonly (readonly string[])[]; manifest?: string }
export const NEEDS: Readonly<Record<FeedKind, readonly Need[]>> = {
  txn: [
    { label: "panel_member_id", any: [["panel_member_id"]] },
    { label: "txn_date", any: [["txn_date"]] },
    { label: "amount", any: [["amount"]] },
    { label: "merchant_raw | merchant_brand", any: [["merchant_raw"], ["merchant_brand"]] },
  ],
  agg: [
    { label: "period_start | period_end", any: [["period_start"], ["period_end"]] },  // the start is derived from the end
    { label: "entity_name", any: [["entity_name"]] },
    { label: "metric + value | <metric column>", any: [["metric", "value"], ...AGG_METRICS.map((m) => [m])] },
    { label: "period_type", any: [["period_type"]], manifest: "period_type" },
  ],
};

type ColMap = Record<string, string | null | undefined>;
const met = (n: Need, map: ColMap, manifest?: Record<string, unknown> | null) =>
  n.any.some((fs) => fs.every((x) => !!map[x])) || (!!n.manifest && !!manifest?.[n.manifest]);

/** A header as a comparable name: camelCase split, accents dropped, lower case, runs of anything else as one "_". */
export function normHeader(s: string): string {
  return String(s ?? "")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .normalize("NFD").replace(/[̀-ͯ]/g, "")
    .toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
}

/** Canonical field -> column for a file's headers. The worker's suggestions win when they name a column of the file and
 *  a field of this kind; then exact canonical names, then aliases (strongest first). A column is never used twice. */
export function suggestMap(columns: readonly string[], kind: FeedKind, given?: Record<string, unknown> | null): Record<string, string> {
  return suggestFrom(columns, CANON[kind], given);
}

function suggestFrom(columns: readonly string[], canon: readonly Canon[], given?: Record<string, unknown> | null): Record<string, string> {
  const out: Record<string, string> = {};
  const used = new Set<string>();
  for (const [field, col] of Object.entries(given ?? {})) {
    if (canon.some((x) => x.field === field) && typeof col === "string" && columns.includes(col) && !used.has(col)) { out[field] = col; used.add(col); }
  }
  const norm = columns.map(normHeader);
  for (const pass of [0, 1]) {
    for (const x of canon) {
      if (out[x.field]) continue;
      for (const name of pass === 0 ? [x.field] : x.alias) {
        const i = norm.findIndex((h, j) => h === name && !used.has(columns[j]));
        if (i >= 0) { out[x.field] = columns[i]; used.add(columns[i]); break; }
      }
    }
  }
  return out;
}

/** Transactions or vendor aggregates, by how many needs of each the headers meet. Ties: transactions. */
export function guessKind(columns: readonly string[]): FeedKind {
  const score = (k: FeedKind) => {
    const m = suggestMap(columns, k);
    return NEEDS[k].filter((n) => met(n, m)).length;
  };
  return score("agg") > score("txn") ? "agg" : "txn";
}

/** The needs of `kind` the column map (and the manifest options) leave unmet, as the worker words them
 *  ("merchant_raw | merchant_brand"). */
export function missingRequired(map: ColMap, kind: FeedKind, manifest?: Record<string, unknown> | null): string[] {
  return NEEDS[kind].filter((n) => !met(n, map, manifest)).map((n) => n.label);
}

/** The fields of the unmet needs (the form marks them). */
export function missingFields(map: ColMap, kind: FeedKind, manifest?: Record<string, unknown> | null): string[] {
  const out: string[] = [];
  for (const n of NEEDS[kind]) if (!met(n, map, manifest)) for (const fs of n.any) for (const x of fs) if (!out.includes(x)) out.push(x);
  return out;
}

/** "req" for a field needed on its own, "alt" for one that meets a need with or instead of others (or of a manifest
 *  option), "" for an optional one. */
export function needOf(field: string, kind: FeedKind): "req" | "alt" | "" {
  let alt = false;
  for (const n of NEEDS[kind]) {
    if (!n.any.some((fs) => fs.includes(field))) continue;
    if (n.any.length === 1 && n.any[0].length === 1 && !n.manifest) return "req";
    alt = true;
  }
  return alt ? "alt" : "";
}

/** The column map the worker accepts: fields it knows (its preview's list when given, else CANON) with a column. */
export function cleanMap(map: ColMap, kind: FeedKind, fields?: readonly unknown[] | null): Record<string, string> {
  return cleanFrom(map, CANON[kind], fields);
}

function cleanFrom(map: ColMap, canon: readonly Canon[], fields?: readonly unknown[] | null): Record<string, string> {
  const known = new Set(Array.isArray(fields) && fields.length ? fields.map(String) : canon.map((x) => x.field));
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(map)) if (known.has(k) && typeof v === "string" && v) out[k] = v;
  return out;
}

// ---------------------------------------------------------------- feed import: the optional member file (panel_member)

/** The panel_member file of a transaction feed (docs/altd.md §8, smfeeds.MEMBER_FIELDS): one row per member, the id
 *  required; panel join / leave dates and demographics optional. Aliases as in CANON. */
export const MEMBER_CANON: readonly Canon[] = [
  f("panel_member_id", true, ...CANON.txn.find((x) => x.field === "panel_member_id")!.alias),
  f("first_seen", false, "first_date", "join_date", "joined", "panel_start", "start_date", "enrolled", "enrollment_date", "first_active"),
  f("last_seen", false, "last_date", "leave_date", "panel_end", "end_date", "exit_date", "last_active"),
  ...["income_band", "income_min", "income_max", "age_band", "member_state", "member_zip3", "weight"].map((x) => CANON.txn.find((c) => c.field === x)!),
];

/** Member field -> column for the member file's headers: the worker's suggested_members first (its preview of that
 *  file), then exact names, then aliases; a column is never used twice. */
export const suggestMemberMap = (columns: readonly string[], given?: Record<string, unknown> | null): Record<string, string> =>
  suggestFrom(columns, MEMBER_CANON, given);

/** The member file's column map the worker accepts (its preview's fields.member when given, else MEMBER_CANON) and the
 *  required field it still lacks (panel_member_id: smfeeds._members_file refuses a map without it). */
export function memberMap(map: ColMap, fields?: readonly unknown[] | null): { column_map: Record<string, string>; missing: string[] } {
  const column_map = cleanFrom(map, MEMBER_CANON, fields);
  return { column_map, missing: column_map.panel_member_id ? [] : ["panel_member_id"] };
}

export interface MemberFile { path: string; map: ColMap; fields?: readonly unknown[] | null; delimiter: string }
/** The parts of POST /api/smf/import that a member file changes (smfeeds.import_feed): members_path and
 *  members_column_map (transaction feeds only), and the top-level delimiter. The worker reads the member file with the
 *  request's delimiter, or sniffs its header when the request has none, while the main file falls back to
 *  manifest.delimiter (the form always sends it there): so the top-level delimiter goes only when the member file
 *  uses the same one (or there is no member file, as before). */
export function importParts(kind: FeedKind, sep: string, member: MemberFile | null):
  { delimiter?: string; members_path?: string; members_column_map?: Record<string, string> } {
  const m = kind === "txn" && member && member.path.trim() ? member : null;
  return {
    ...(sep && (!m || m.delimiter === sep) ? { delimiter: sep } : {}),
    ...(m ? { members_path: m.path.trim(), members_column_map: memberMap(m.map, m.fields).column_map } : {}),
  };
}

// ---------------------------------------------------------------- feed import: what the preview read in the first rows

export type DateGuess = "" | "DD/MM/YYYY" | "MM/DD/YYYY";
export type DecimalGuess = "" | "," | ".";
const asDateGuess = (x: unknown): DateGuess => (x === "DD/MM/YYYY" || x === "MM/DD/YYYY" ? x : "");

/** What smfeeds.preview read in the file's first rows, as the import form's Dates and Decimal options pre-select it:
 *  the day / month order of slash dates (date_format_guess) and the decimal separator (decimal_guess: "," when cells
 *  such as "56.789,50" or "12,5" tell; "1.234" alone reads either way); "" = automatic (the preview could not tell, or a
 *  worker without the guess). */
export function previewGuess(d: unknown): { date: DateGuess; decimal: DecimalGuess } {
  const o = d && typeof d === "object" && !Array.isArray(d) ? (d as { date_format_guess?: unknown; decimal_guess?: unknown }) : {};
  return {
    date: asDateGuess(o.date_format_guess),
    decimal: o.decimal_guess === "," || o.decimal_guess === "." ? o.decimal_guess : "",
  };
}

export interface MemberDateNote {
  /** "none" = the member preview gave no slash-date guess; "hint" = show the guess read from its first rows;
   *  "conflict" = Dates (or the main preview's guess) is set to another format and contradicts the member guess. */
  kind: "none" | "hint" | "conflict";
  /** The member preview's date_format_guess ("" when none). */
  guess: DateGuess;
  /** The format compared against (Dates when chosen, else the main preview's guess; "" when neither). */
  expected: string;
}

/** How the member preview's date_format_guess compares with the import form's Dates option and the main preview's guess:
 *  while Dates is automatic and the main guess is empty, a member guess pre-selects nothing and is shown as a hint;
 *  when Dates is set (or the main guess is known) and the member guess differs, the form warns that the member file's
 *  dates read the other way. Accepts a member preview object or its extracted DateGuess. */
export function memberDateNote(member: unknown, dates: string, mainGuess: DateGuess = ""): MemberDateNote {
  const guess = typeof member === "string" ? asDateGuess(member) : previewGuess(member).date;
  if (!guess) return { kind: "none", guess: "", expected: "" };
  const d = String(dates ?? "").trim().toUpperCase();
  const expected = d || asDateGuess(mainGuess);
  if (expected && expected !== guess) return { kind: "conflict", guess, expected };
  return { kind: "hint", guess, expected };
}

/** The manifest's income_band_map typed as text: "low: 0-50000; middle: 50000-125000; high: 125000+" (also "=",
 *  "<50k", "50k-125k", "125k+", line breaks between bands) -> {band: [min, max]} with null for an open end; {} for
 *  nothing; null when a part cannot be read. */
export function parseBandMap(text: string): Record<string, [number | null, number | null]> | null {
  const out: Record<string, [number | null, number | null]> = {};
  const amt = (s: string): number | null => {
    const m = /^(\d+(?:\.\d+)?)(k|m)?$/i.exec(s.replace(/R\$|US\$|\$|[\s,_]/g, ""));
    if (!m) return null;
    return Number(m[1]) * (m[2] ? (m[2].toLowerCase() === "k" ? 1e3 : 1e6) : 1);
  };
  for (const part of String(text ?? "").split(/[;\n]+/)) {
    const s = part.trim();
    if (!s) continue;
    const m = /^(.+?)\s*[:=]\s*(.+)$/.exec(s);
    if (!m) return null;
    const label = m[1].trim(), r = m[2].trim();
    let lo: number | null = null, hi: number | null = null, x: RegExpExecArray | null;
    if ((x = /^(?:<=|≤|<|up to|até)\s*(.+)$/i.exec(r))) hi = amt(x[1]);
    else if ((x = /^(.+?)\s*\+$/.exec(r)) || (x = /^(?:>=|≥|>)\s*(.+)$/.exec(r))) lo = amt(x[1]);
    else if ((x = /^(.+?)\s*(?:-|–|to|a)\s*(.+)$/i.exec(r))) { lo = amt(x[1]); hi = amt(x[2]); if (lo == null || hi == null || hi < lo) return null; }
    else return null;
    if (lo == null && hi == null) return null;
    out[label] = [lo, hi];
  }
  return out;
}

/** Preview rows (lists aligned with the columns, or objects keyed by column) as text cells in column order. */
export function sampleRows(columns: readonly string[], sample: unknown): string[][] {
  if (!Array.isArray(sample)) return [];
  const cell = (x: unknown) => (x == null ? "" : typeof x === "object" ? JSON.stringify(x) : String(x));
  const out: string[][] = [];
  for (const r of sample) {
    if (Array.isArray(r)) out.push(columns.map((_, i) => cell(r[i])));
    else if (r && typeof r === "object") out.push(columns.map((c) => cell((r as Record<string, unknown>)[c])));
  }
  return out;
}

/** The import report's rejection reasons ({reason: count}, {reason: [examples]} or [{reason, count}]) as rows, the
 *  most frequent first; `examples` ({reason: [file line numbers]}, as smfeeds reports them) fill the detail. */
export function reasonRows(reasons: unknown, examples?: unknown): { reason: string; count: number | null; detail: string }[] {
  if (reasons == null) return [];
  const rows: { reason: string; count: number | null; detail: string }[] = [];
  const show = (xs: readonly unknown[]) => xs.slice(0, 5).map((x) => (typeof x === "object" ? JSON.stringify(x) : String(x))).join(", ");
  const add = (reason: unknown, v: unknown) => rows.push({
    reason: String(reason ?? ""),
    count: isNum(v) ? v : Array.isArray(v) ? v.length : null,
    detail: isNum(v) || v == null ? "" : Array.isArray(v) ? show(v) : String(v),
  });
  if (Array.isArray(reasons)) {
    for (const r of reasons) {
      if (r && typeof r === "object") { const o = r as Record<string, unknown>; add(o.reason ?? o.error ?? o.code ?? "", o.count ?? o.n ?? o.rows ?? null); }
      else add(r, null);
    }
  } else if (typeof reasons === "object") for (const [k, v] of Object.entries(reasons as Record<string, unknown>)) add(k, v);
  else add(reasons, null);
  const ex = examples && typeof examples === "object" && !Array.isArray(examples) ? (examples as Record<string, unknown>) : {};
  for (const r of rows) if (!r.detail && Array.isArray(ex[r.reason]) && (ex[r.reason] as unknown[]).length) r.detail = show(ex[r.reason] as unknown[]);
  return rows.filter((r) => r.reason).sort((a, b) => (b.count ?? -1) - (a.count ?? -1));
}

const REASONS: Record<string, [string, string]> = {
  missing_member: ["sem panel_member_id", "no panel_member_id"],
  bad_date: ["data ilegível", "unreadable date"],
  date_out_of_range: ["data fora do intervalo (antes de 1990 ou no futuro)", "date out of range (before 1990 or in the future)"],
  bad_amount: ["valor ilegível", "unreadable amount"],
  zero_amount: ["valor zero", "zero amount"],
  missing_merchant: ["sem comerciante (merchant_raw e merchant_brand vazios)", "no merchant (merchant_raw and merchant_brand empty)"],
  bad_currency: ["moeda inválida (3 letras)", "invalid currency (3 letters)"],
  bad_period_type: ["period_type inválido (D, W, M ou Q)", "invalid period_type (D, W, M or Q)"],
  missing_entity: ["sem entity_name", "no entity_name"],
  unknown_metric: ["métrica desconhecida", "unknown metric"],
  bad_value: ["valor da métrica ilegível", "unreadable metric value"],
  no_value: ["linha sem nenhum valor de métrica", "row without any metric value"],
};

/** A rejection code of the import report in words ("bad_date" -> "unreadable date"); unknown codes as they came. */
export const reasonLabel = (code: string, lang: Lang): string => REASONS[code]?.[lang === "en" ? 1 : 0] ?? code;

// ---------------------------------------------------------------- periods and dates

const MON = {
  pt: ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"],
  en: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
};
const pad2 = (x: number) => String(x).padStart(2, "0");
const monthEnd = (y: number, m: number) => `${y}-${pad2(m)}-${pad2(new Date(Date.UTC(y, m, 0)).getUTCDate())}`;

/** "2026-09" -> "Sep 26" (en) / "set/26" (pt); anything else as it came. */
export function monthLabel(ym: string, lang: Lang): string {
  const m = /^(\d{4})-(\d{2})/.exec(ym ?? "");
  const i = m ? Number(m[2]) - 1 : -1;
  if (!m || i < 0 || i > 11) return ym ?? "";
  return lang === "en" ? `${MON.en[i]} ${m[1].slice(2)}` : `${MON.pt[i]}/${m[1].slice(2)}`;
}

/** A period's date for a chart (its end): a period object ({end} first, then its label, then {start}), an ISO date,
 *  "YYYY-MM" (month end) or a quarter ("2025Q3", "2025-Q3", "Q3 2025", "3Q25": quarter end); null otherwise. */
export function periodDate(p: unknown): string | null {
  if (p == null) return null;
  if (typeof p === "object" && !Array.isArray(p)) {
    const o = p as Record<string, unknown>;
    return periodDate(o.end) ?? periodDate(o.period_end) ?? periodDate(o.label) ?? periodDate(o.start) ?? periodDate(o.period_start);
  }
  if (typeof p !== "string") return null;
  const s = p.trim();
  let m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s);
  if (m) {
    const mo = Number(m[2]), d = Number(m[3]);
    return mo >= 1 && mo <= 12 && d >= 1 && d <= 31 ? `${m[1]}-${m[2]}-${m[3]}` : null;
  }
  m = /^(\d{4})-(\d{2})$/.exec(s);
  if (m) { const mo = Number(m[2]); return mo >= 1 && mo <= 12 ? monthEnd(Number(m[1]), mo) : null; }
  m = /^(\d{4})\s*-?\s*Q([1-4])$/i.exec(s);                 // 2025Q3, 2025-Q3, 2025 Q3
  if (m) return monthEnd(Number(m[1]), Number(m[2]) * 3);
  m = /^Q([1-4])\s*-?\s*(\d{4})$/i.exec(s);                 // Q3 2025
  if (m) return monthEnd(Number(m[2]), Number(m[1]) * 3);
  m = /^([1-4])[QT](\d{2})$/i.exec(s);                      // 3Q25, 3T25
  if (m) return monthEnd(2000 + Number(m[2]), Number(m[1]) * 3);
  return null;
}

/** How a period reads in tables and under the mix bars, from its end date by frequency: Q "3Q25" (en) / "3T25" (pt),
 *  M "Sep 25" / "set/25", Y "2025", W and D the end date; the worker's label when there is no date to read. */
export function periodLabel(p: unknown, period: string, lang: Lang): string {
  const d = periodDate(p);
  const label = p && typeof p === "object" ? labelOf((p as { label?: unknown }).label, lang) : typeof p === "string" ? p : "";
  if (!d) return label || "—";
  const [y, m, dd] = d.split("-");
  const fq = String(period ?? "").toUpperCase();
  if (fq === "Q") return `${Math.ceil(Number(m) / 3)}${lang === "en" ? "Q" : "T"}${y.slice(2)}`;
  if (fq === "M") return monthLabel(`${y}-${m}`, lang);
  if (fq === "Y" || fq === "A") return y;
  return lang === "en" ? d : `${dd}/${m}/${y.slice(2)}`;
}

// ---------------------------------------------------------------- series hygiene

const ISO = /^\d{4}-\d{2}-\d{2}$/;

/** Points as lightweight-charts needs them: [YYYY-MM-DD, value], ascending, unique dates (the last of a duplicate wins);
 *  a value that is not a finite number becomes null (a gap); a row without a valid date is dropped. */
export function cleanPoints(points: unknown): Pt[] {
  if (!Array.isArray(points)) return [];
  const by = new Map<string, number | null>();
  for (const p of points) {
    if (!Array.isArray(p)) continue;
    const d = typeof p[0] === "string" ? p[0].slice(0, 10) : "";
    if (!ISO.test(d)) continue;
    by.set(d, isNum(p[1]) ? p[1] : null);
  }
  return [...by.entries()].sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
}

/** Periods (objects or labels) and the values aligned with them, as clean chart points dated at each period's end. */
export function zipPoints(periods: readonly unknown[] | null | undefined, values: readonly unknown[] | null | undefined): Pt[] {
  return cleanPoints((periods ?? []).map((p, i) => [periodDate(p), values?.[i]]));
}

/** Values times `k` (growth decimals as percent points for a % axis); nulls stay. */
export const scalePts = (pts: readonly Pt[], k: number): Pt[] => pts.map(([d, x]) => [d, x == null ? null : x * k]);

/** A level series rebased so its first positive value is 100 (series of different units on one axis). */
export function rebase100(pts: readonly Pt[]): Pt[] {
  const base = pts.find(([, x]) => x != null && x > 0)?.[1] ?? null;
  return pts.map(([d, x]) => [d, base == null || x == null ? null : (x / base) * 100]);
}

/** The last point with a value, or null. */
export function lastValue(pts: readonly Pt[]): { date: string; value: number } | null {
  for (let i = pts.length - 1; i >= 0; i--) if (pts[i][1] != null) return { date: pts[i][0], value: pts[i][1] as number };
  return null;
}

/** Points from `start` (YYYY-MM-DD) on. */
export const fromDate = (pts: readonly Pt[], start: string): Pt[] => pts.filter(([d]) => d >= start);

/** The ISO date `years` before `end` (the chart windows). */
export function yearsBefore(end: string, years: number): string {
  const d = new Date(`${end}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return "0000-01-01";
  d.setUTCFullYear(d.getUTCFullYear() - years);
  return d.toISOString().slice(0, 10);
}

// ---------------------------------------------------------------- tickers, feeds, brands, cohorts

/** A panel's mapped ticker as the security id the command line takes: ids with a market ("WMT.US") and B3 codes
 *  ("MGLU3") stay; "WMT US" and a bare US ticker on a US panel become "WMT.US". */
export function secId(ticker: unknown, region: string): string {
  const s = String(ticker ?? "").trim().toUpperCase();
  if (!s || s.includes(".") || /^[A-Z]{4}\d{1,2}[A-Z]?$/.test(s)) return s;
  const us = /^([A-Z0-9-]+)\s+US$/.exec(s);
  if (us) return `${us[1]}.US`;
  return String(region).toUpperCase() === "US" && /^[A-Z0-9-]+$/.test(s) ? `${s}.US` : s;
}

/** A security id as a short ticker ("WMT.US" -> "WMT"). */
export const tickerText = (sec: string) => sec.replace(/\.US$/, "");

/** The panels a region's chart starts with: the card nowcasts (CARTS, Visa) first, then the heatmap's first rows. */
export function defaultPanels(ids: readonly string[], max = 3): string[] {
  const now = ids.filter((x) => /(^|\.)(CARTS|VISA)(\.|$)/i.test(x));
  return [...new Set([...now, ...ids])].slice(0, max);
}

export interface FeedLike { id?: unknown; synthetic?: unknown; rows?: unknown }
/** The feed to show: the saved one while it exists, else the first real feed with rows, else the first. */
export function pickFeed<T extends FeedLike>(feeds: readonly T[], saved: string | null | undefined): T | null {
  return feeds.find((x) => saved != null && String(x.id) === saved)
    ?? feeds.find((x) => !x.synthetic && isNum(x.rows) && x.rows > 0) ?? feeds[0] ?? null;
}

/** A feed of vendor aggregates (panel_agg) rather than transactions: it has no product mix (the mix classifies each new
 *  sign-up's first charge, so smfeeds.mix refuses it) and no panel members to normalise cohorts by. */
export const isAgg = (feed: unknown): boolean => !!feed && typeof feed === "object" && (feed as { kind?: unknown }).kind === "agg";

/** What the Cohorts table can show (smfeeds.cohorts). A transaction feed's y/y is of sales per 1,000 active members of
 *  each cohort, beside those sales and the members. An aggregates feed has no members: its y/y is of the vendor's sales
 *  as delivered and its normalised sales are the vendor's own (only when every row came panel-normalised). A column no
 *  cohort has a value in is left out. */
export function cohortCols(feed: unknown, series: readonly { sales_norm?: unknown; members?: unknown }[]): { agg: boolean; norm: boolean; members: boolean } {
  const any = (k: "sales_norm" | "members") => series.some((s) => !!s && Array.isArray(s[k]) && (s[k] as unknown[]).some(isNum));
  return { agg: isAgg(feed), norm: any("sales_norm"), members: any("members") };
}

const anyNum = (x: unknown): boolean => Array.isArray(x) && x.some(isNum);
const prop = (o: unknown, k: string): unknown => (o && typeof o === "object" && !Array.isArray(o) ? (o as Record<string, unknown>)[k] : undefined);

/** Whether an /api/smf/observed answer has a value of a metric: in its levels ("metrics"), its y/y, or either, at the
 *  top or in a breakout group. */
export function hasValues(d: unknown, key: string, where: "metrics" | "yoy" | "any" = "any"): boolean {
  const parts = where === "any" ? ["metrics", "yoy"] : [where];
  const srcs = [d, ...(Array.isArray(prop(prop(d, "breakout"), "groups")) ? (prop(prop(d, "breakout"), "groups") as unknown[]) : [])];
  return srcs.some((s) => parts.some((p) => anyNum(prop(prop(s, p), key))));
}

/** What Observed shows besides sales, transactions, customers and their ratios (smfeeds.observed). A transaction feed
 *  always has active panel members and sales per 1,000 of them. An aggregates feed has no panel members, and sales per
 *  1,000 members only when the answer has values for them: there the Active members tile and column and the Sales per
 *  1k members chip, tile and column are left out unless the answer has them (as cohortCols does on Cohorts). */
export function obsCols(feed: unknown, d: unknown): { agg: boolean; norm: boolean; members: boolean } {
  const agg = isAgg(feed);
  return { agg, norm: !agg || hasValues(d, "sales_norm"), members: !agg || hasValues(d, "members") };
}

/** Why a y/y chart has no line: "short" when the answer has values of the metric but no y/y yet (less than a year of
 *  the brand's data), "none" when it has no value at all (an aggregates feed that does not deliver the metric, or no
 *  rows for the choice): then "the feed needs more than a year of data" would be false. */
export const obsGap = (d: unknown, key: string): "short" | "none" => (hasValues(d, key, "metrics") ? "short" : "none");
/** The same for the Cohorts chart: "none" when no cohort has a sales value (no cohort rows for the period). */
export const cohortGap = (series: readonly { sales?: unknown; sales_norm?: unknown }[]): "short" | "none" =>
  (series.some((s) => !!s && (anyNum(s.sales) || anyNum(s.sales_norm))) ? "short" : "none");

/** The periods /api/smf/observed and /cohorts accept (smfeeds.PERIOD_NAMES), in the toolbar's order. */
export const VIEW_PERIODS = ["W", "M", "Q"] as const;
export type ViewPeriod = (typeof VIEW_PERIODS)[number];

function cleanPeriodTypes(x: unknown): string[] {
  const pt = prop(x, "period_types");
  if (!Array.isArray(pt)) return [];
  const out: string[] = [];
  for (const item of pt) {
    const k = String(item ?? "").trim().toUpperCase();
    if (["D", "W", "M", "Q"].includes(k) && !out.includes(k)) out.push(k);
  }
  return out;
}

/** The period types of an aggregates feed (or of its selected brand, when present) as GET /api/smf/feeds or
 *  /api/smf/brands lists them ("period_types": D / W / M / Q), upper-cased, once each; the brand's own list wins over
 *  the feed's when present (as a brand row or matched by name in feed.brands[]); [] when neither says (a transaction
 *  feed, a worker without the list). */
export function feedPeriodTypes(feed: unknown, brand?: unknown): string[] {
  if (brand != null) {
    if (typeof brand === "object" && !Array.isArray(brand)) {
      const bt = cleanPeriodTypes(brand);
      if (bt.length) return bt;
    }
    const name = typeof brand === "string" ? brand : typeof prop(brand, "brand") === "string" ? (prop(brand, "brand") as string) : "";
    const list = prop(feed, "brands");
    if (name && Array.isArray(list)) {
      const hit = list.find((x) => prop(x, "brand") === name);
      const bt = cleanPeriodTypes(hit);
      if (bt.length) return bt;
    }
  }
  return cleanPeriodTypes(feed);
}

/** The period choices of Observed or Cohorts and the one to open on. A transaction feed, or an aggregates feed whose
 *  brand and feed rows do not list period types, keeps the fixed choices: Observed W / M / Q from M, Cohorts M / Q
 *  from Q. For a brand of an aggregates feed, both Observed and Cohorts offer the same choices from the brand's
 *  "period_types" (when present, else the feed's): its own W / M / Q types, plus W, M and Q when it has D rows (both
 *  routes sum daily rows into any W / M / Q period the brand has no rows of). The saved preference wins when offered;
 *  otherwise it falls back to the first of Q / M / W offered without overwriting the preference. */
export function periodChoices(feed: unknown, page: "observed" | "cohorts", saved?: unknown, brand?: unknown): { periods: ViewPeriod[]; period: ViewPeriod } {
  const types = isAgg(feed) ? feedPeriodTypes(feed, brand) : [];
  let periods: ViewPeriod[] = VIEW_PERIODS.filter((p) => types.includes(p) || types.includes("D"));
  let first: ViewPeriod;
  if (periods.length) first = (["Q", "M", "W"] as const).find((p) => periods.includes(p)) ?? periods[0];
  else if (page === "cohorts") { periods = ["M", "Q"]; first = "Q"; }
  else { periods = ["W", "M", "Q"]; first = "M"; }
  const s = typeof saved === "string" ? saved.trim().toUpperCase() : "";
  return { periods, period: periods.find((p) => p === s) ?? first };
}

export interface BrandLike { brand?: unknown; sales?: unknown; rows?: unknown }
/** The brand to show: the saved one while the feed has it, else the first matching `prefer` (Netflix on Product Mix),
 *  else the biggest by sales (by rows when no brand has sales). */
export function pickBrand(brands: readonly BrandLike[], saved: string | null | undefined, prefer?: RegExp): string | null {
  const names = brands.map((b) => (typeof b.brand === "string" ? b.brand : "")).filter(Boolean);
  if (saved && names.includes(saved)) return saved;
  const hit = prefer ? names.find((x) => prefer.test(x)) : undefined;
  if (hit) return hit;
  const bySales = brands.some((b) => isNum(b.sales));
  let best: string | null = null, top = -Infinity;
  for (const b of brands) {
    if (typeof b.brand !== "string" || !b.brand) continue;
    const v = bySales ? (isNum(b.sales) ? b.sales : -Infinity) : isNum(b.rows) ? b.rows : 0;
    if (v > top) { top = v; best = b.brand; }
  }
  return best;
}

const COHORT_NAMES: Record<string, [string, string]> = {
  low: ["Renda baixa", "Low income"], middle: ["Renda média", "Middle income"], mid: ["Renda média", "Middle income"],
  high: ["Renda alta", "High income"], online: ["Online", "Online"], in_store: ["Loja física", "In-store"],
  instore: ["Loja física", "In-store"], unknown: ["Desconhecido", "Unknown"], new: ["Novos", "New"],
  returning: ["Recorrentes", "Returning"], all: ["Todos", "All"], total: ["Total", "Total"],
};

/** A cohort key as a label ("high" -> "High income", "in_store" -> "In-store"); other keys (income bands a vendor
 *  defines, "<50k") as they came. */
export function cohortLabel(key: unknown, lang: Lang): string {
  const k = String(key ?? "").trim();
  const hit = COHORT_NAMES[k.toLowerCase()];
  return hit ? hit[lang === "en" ? 1 : 0] : k || "—";
}
