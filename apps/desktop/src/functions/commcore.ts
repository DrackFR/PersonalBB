// Pure logic of the commodity screens (COMM, CT, CCRV, CFVL, SEAS units): facets, search words, search links, curve
// differences and unit conversions. No DOM, no settings, no network: tested by tests/commcore.test.ts.

// ------------------------------------------------------------------ COMM: products and facets

export interface Product {
  id: string; pt: string; en: string; cls: string; type: "OUTRIGHT" | "SPREAD"; spread: string | null; src: string; exchange: string | null;
  loc: string; unit: string | null; size: string | null; tick?: number | null; settle?: string | null; curve: string | null; sec: string | null;
  cot: string | null; words: string; oi: number | null; active: boolean; last: number | null; chg: number | null; pct: number | null;
  date: string | null; contract: string | null; source: string | null; cyc?: string | null;
  /** why there is no price (CFTC-only products without a free source), as [pt, en] */
  note?: [string, string] | null;
  /** the price is older than the freshness window (shown with its date) */
  stale?: boolean;
  legs?: { root: string; weight: number; month: string; sec: string | null }[];
}
export interface FacetLabel { pt: string; en: string; parent: string | null }
export type FacetKey = "cls" | "type" | "src" | "loc" | "spread";
export type Facets = Record<FacetKey, Record<string, FacetLabel>>;
export const FACETS: FacetKey[] = ["cls", "type", "src", "loc", "spread"];
/** What narrows the list: the facet values picked, the free words, the stars and the inactive products. */
export interface Query { pick: Partial<Record<FacetKey, string[]>>; text: string; fav: boolean; inactive: boolean }
export const emptyQuery = (): Query => ({ pick: {}, text: "", fav: false, inactive: false });

export const foldText = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase();

/** A value and everything under it ("ENERGY" → ENERGY, CRUDE, GAS…). */
export function withChildren(labels: Record<string, FacetLabel>, key: string): Set<string> {
  const out = new Set([key]);
  for (let grew = true; grew;) {
    grew = false;
    for (const [k, l] of Object.entries(labels)) if (l.parent && out.has(l.parent) && !out.has(k)) { out.add(k); grew = true; }
  }
  return out;
}

const valueOf = (p: Product, f: FacetKey) => p[f] ?? "";
const hay = new WeakMap<Product, string>();
const hayOf = (p: Product) => {
  let h = hay.get(p);
  if (h === undefined) { h = foldText([p.pt, p.en, p.id, p.exchange ?? "", p.words, p.contract ?? ""].join(" ")); hay.set(p, h); }
  return h;
};

/** Products that pass the query (`skip`: leave one facet out, for that facet's own counts). */
export function search(items: Product[], q: Query, facets: Facets, stars: Set<string>, skip?: FacetKey): Product[] {
  const sets = FACETS.filter((f) => f !== skip && q.pick[f]?.length)
    .map((f) => [f, new Set(q.pick[f]!.flatMap((k) => [...withChildren(facets[f], k)]))] as const);
  const words = foldText(q.text).split(/[^A-Z0-9:+&.=/-]+/).filter(Boolean);
  return items.filter((p) => (q.inactive || p.active) && (!q.fav || stars.has(p.id))
    && sets.every(([f, s]) => s.has(valueOf(p, f))) && words.every((w) => hayOf(p).includes(w)));
}

/** Count of each value of a facet, parents including their children, over the other facets' result. */
export function counts(items: Product[], q: Query, facets: Facets, stars: Set<string>, f: FacetKey): Map<string, number> {
  const out = new Map<string, number>();
  for (const p of search(items, q, facets, stars, f)) {
    for (let k: string | null = valueOf(p, f) || null; k; k = facets[f][k]?.parent ?? null) out.set(k, (out.get(k) ?? 0) + 1);
  }
  return out;
}

/** Adds or takes away a facet value; picking a parent drops its children's picks (they are included). */
export function toggle(q: Query, facets: Facets, f: FacetKey, key: string): Query {
  const cur = q.pick[f] ?? [];
  const under = withChildren(facets[f], key);
  const next = cur.includes(key) ? cur.filter((k) => k !== key) : [...cur.filter((k) => !under.has(k)), key];
  return { ...q, pick: { ...q.pick, [f]: next } };
}

/** Words people use for a facet value besides its label (folded, both languages). */
const SYNONYMS: [FacetKey, string, string[]][] = [
  ["cls", "CRUDE", ["OIL", "CRUDE", "PETROLEO", "CRU"]], ["cls", "PRODUCTS", ["REFINED", "DERIVADOS", "FUEL", "FUELS", "COMBUSTIVEL", "COMBUSTIVEIS"]],
  ["cls", "GAS", ["GAS", "NATGAS", "LNG"]], ["cls", "NGL", ["NGL", "PROPANE", "GLP", "PROPANO"]], ["cls", "POWER", ["POWER", "ELECTRICITY", "ENERGIA ELETRICA", "ELETRICIDADE"]],
  ["cls", "ENERGY", ["ENERGY", "ENERGIA"]], ["cls", "AGRI", ["AGRICULTURE", "AGRICULTURA", "AGRICOLAS", "AGS"]], ["cls", "GRAINS", ["GRAIN", "GRAINS", "GRAOS"]],
  ["cls", "OILSEEDS", ["OILSEED", "OILSEEDS", "OLEAGINOSAS"]], ["cls", "SOFTS", ["SOFT", "SOFTS"]], ["cls", "LIVESTOCK", ["LIVESTOCK", "PECUARIA", "CATTLE", "MEAT"]],
  ["cls", "DAIRY", ["DAIRY", "LATICINIOS"]], ["cls", "METALS", ["METAL", "METALS", "METAIS", "MINING"]], ["cls", "PRECIOUS", ["PRECIOUS", "PRECIOSOS"]],
  ["cls", "CARBON", ["CARBON", "CARBONO", "EMISSIONS", "EMISSOES"]], ["cls", "ENV", ["ENVIRONMENT", "ENVIRONMENTAL", "AMBIENTAL", "AMBIENTAIS"]],
  ["cls", "REC", ["REC", "RECS", "RENEWABLE"]], ["cls", "INDEX", ["INDEX", "INDICES", "INDICE"]],
  ["type", "SPREAD", ["SPREAD", "SPREADS", "DIFFERENTIAL", "DIFERENCIAL", "DIFERENCIAIS"]], ["type", "OUTRIGHT", ["OUTRIGHT", "OUTRIGHTS", "SIMPLES"]],
  ["spread", "PRODUCT", ["CRACK", "CRACKS", "CRUSH"]], ["spread", "LOCATION", ["BASIS", "BASE LOCAL"]], ["spread", "CALENDAR", ["CALENDAR", "CALENDARIO"]], ["spread", "RATIO", ["RATIO", "RAZAO"]],
  ["loc", "US", ["US", "USA", "U.S.", "EUA", "UNITED STATES", "ESTADOS UNIDOS", "AMERICAN", "AMERICANO"]], ["loc", "CAN", ["CANADA", "CANADIAN"]], ["loc", "BR", ["BRAZIL", "BRASIL", "BRAZILIAN"]],
  ["loc", "EU", ["EUROPE", "EUROPA", "EUROPEAN", "EUROPEU"]], ["loc", "AS", ["ASIA", "ASIAN"]], ["loc", "ME", ["MIDDLE EAST", "ORIENTE MEDIO"]], ["loc", "NL", ["NETHERLANDS", "HOLANDA", "DUTCH"]],
];
const STOP = new Set(("WHICH WHAT ARE THE A AN OF IN ON FOR TO IS LOCATED CONTRACTS CONTRACT PRODUCTS PRODUCT FUTURES SHOW ME LIST ALL WITH FROM AND OR "
  + "QUAIS QUAL SAO OS AS O DE DO DA DOS DAS NO NA NOS NAS EM PARA E OU LOCALIZADOS LOCALIZADAS CONTRATOS CONTRATO PRODUTOS PRODUTO FUTUROS MOSTRE COM TODOS").split(" "));

/** "which oil spreads contracts are located in the US?" → facets CRUDE, SPREAD, US; what is no facet stays as free words.
 *  Deterministic: labels of the facets in both languages plus SYNONYMS, longest phrase first. */
export function parseQuestion(text: string, facets: Facets, base: Query = emptyQuery()): Query {
  let rest = ` ${foldText(text).replace(/[?!,;"'()]/g, " ").replace(/\s+/g, " ").trim()} `;
  const phrases: [string, FacetKey, string][] = [];
  for (const [f, key, words] of SYNONYMS) if (facets[f][key]) for (const w of words) phrases.push([w, f, key]);
  for (const f of FACETS) for (const [key, l] of Object.entries(facets[f])) for (const w of [l.pt, l.en]) phrases.push([foldText(w), f, key]);
  phrases.sort((a, b) => b[0].length - a[0].length);
  let q: Query = { ...base, pick: { ...base.pick } };
  for (const [w, f, key] of phrases) {
    if (w.length < 2 || !rest.includes(` ${w} `)) continue;
    rest = rest.replaceAll(` ${w} `, " ");
    if (!(q.pick[f] ?? []).includes(key)) q = { ...q, pick: { ...q.pick, [f]: [...(q.pick[f] ?? []), key] } };
  }
  const words = rest.trim().split(" ").filter((w) => w && !STOP.has(w));
  return { ...q, text: words.join(" ") };
}

/** Command tails of a query ("CLS:CRUDE TYPE:SPREAD Q:MIDLAND"), so a search travels as a command. */
export function toTails(q: Query): string[] {
  const out = FACETS.flatMap((f) => (q.pick[f] ?? []).map((k) => `${f.toUpperCase()}:${k}`));
  for (const w of foldText(q.text).split(/\s+/).filter(Boolean)) out.push(`Q:${w}`);
  if (q.fav) out.push("FAV");
  if (q.inactive) out.push("INACTIVE");
  return out;
}

/** The query and the product (a root, an alias, a security id) that a command's tails name. */
export function fromTails(tails: string[], facets: Facets): { query: Query; rest: string[] } {
  const q = emptyQuery();
  const words: string[] = [], rest: string[] = [];
  for (const tk of tails) {
    const m = /^(CLS|TYPE|SRC|LOC|SPREAD):([A-Z0-9]+)$/.exec(tk);
    const f = m && (m[1].toLowerCase() as FacetKey);
    if (m && f && facets[f][m[2]]) q.pick[f] = [...(q.pick[f] ?? []), m[2]];
    else if (tk.startsWith("Q:")) words.push(tk.slice(2));
    else if (tk === "FAV") q.fav = true;
    else if (tk === "INACTIVE") q.inactive = true;
    else rest.push(tk);
  }
  return { query: { ...q, text: words.join(" ") }, rest };
}

/** What a typed security means as a product word: "CL_F.YF" / "CL=F" / "CLF27.NYM.YF" / "BRENT.CMD" → CL / CL / CL / BRENT. */
export const rootWord = (raw: string) => raw.toUpperCase().replace(/\.(YF|CMD|FX|IDX)$/, "").replace(/[=_]F$/, "").replace(/\.(NYM|CMX|CBT|NYB|CME)$/, "")
  .replace(/^([A-Z0-9]{1,3})[FGHJKMNQUVXZ]\d{2}$/, "$1");

export const findProduct = (items: Product[], raw: string): Product | undefined => {
  const w = rootWord(raw);
  return items.find((p) => p.id === w) ?? items.find((p) => p.words.split(" ").includes(w));
};

/** "Related Search": a question that adds the largest facet value not yet picked to the search on screen. */
export function relatedQuestion(items: Product[], q: Query, facets: Facets, stars: Set<string>, lang: "pt" | "en"): string | null {
  const found = search(items, q, facets, stars);
  if (found.length < 3) return null;
  const order: FacetKey[] = ["type", "loc", "cls"];
  const f = order.find((k) => !q.pick[k]?.length);
  const label = (ff: FacetKey, k: string) => facets[ff][k]?.[lang].toLowerCase() ?? k;
  let add: string | undefined;
  if (f) {
    const c = [...counts(items, q, facets, stars, f)].filter(([k, n]) => n < found.length && n > 0 && !(f === "type" && k === "OUTRIGHT")
      && (f !== "cls" || facets.cls[k]?.parent)).sort((a, b) => b[1] - a[1]);
    add = c[0]?.[0];
  }
  const cls = [...(q.pick.cls ?? []), ...(f === "cls" && add ? [add] : [])].map((k) => label("cls", k)).join(" / ");
  const type = [...(q.pick.type ?? []), ...(f === "type" && add ? [add] : [])][0];
  const loc = [...(q.pick.loc ?? []), ...(f === "loc" && add ? [add] : [])].map((k) => facets.loc[k]?.[lang] ?? k).join(" / ");
  if (!cls && !type && !loc) return null;
  if (f && !add) return null;
  if (!f) return null;
  const spread = type === "SPREAD";
  return lang === "en"
    ? `which ${[cls, spread ? "spreads" : ""].filter(Boolean).join(" ")} contracts are ${loc ? `located in ${loc}` : "listed"}?`.replace(/\s+/g, " ")
    : `quais contratos de ${[cls || "commodities", spread ? "spread" : ""].filter(Boolean).join(" ")} ${loc ? `em ${loc}` : "existem"}?`.replace(/\s+/g, " ");
}

// ------------------------------------------------------------------ CCRV: curves

export interface Vertex {
  symbol: string; sec: string | null; month: string; expiry: string; value: number; prev: number | null; kind: "last" | "settle"; date: string;
  open?: number | null; high?: number | null; low?: number | null; volume?: number | null; oi?: number | null; bid?: number | null; ask?: number | null;
  epoch?: number | null; expiry_rule?: boolean;
}
/** One value per contract month, ascending (the chart's axis is the contract month). */
export const byMonth = (pts: Vertex[]): Vertex[] => [...new Map(pts.map((p) => [p.month, p])).values()].sort((a, b) => a.month.localeCompare(b.month));
export const monthTime = (month: string) => `${month}-01`;

/** a − b at the contract months both have. Nothing is interpolated. */
export function difference(a: Vertex[], b: Vertex[]): { month: string; value: number }[] {
  const other = new Map(b.map((p) => [p.month, p.value]));
  return byMonth(a).flatMap((p) => { const x = other.get(p.month); return x === undefined ? [] : [{ month: p.month, value: p.value - x }]; });
}

/** Every month from the first to the last, so far vertices that skip months keep their distance on the axis. */
export function monthGrid(first: string, last: string): string[] {
  const out: string[] = [];
  let [y, m] = first.split("-").map(Number);
  while (out.length < 600) {
    const k = `${y}-${String(m).padStart(2, "0")}`;
    if (k > last) break;
    out.push(k);
    if (++m > 12) { m = 1; y++; }
  }
  return out;
}

/** Contango / backwardation between the first vertex and the one closest to a year later. */
export function slope(pts: Vertex[]): { months: number; value: number; pct: number } | null {
  const p = byMonth(pts);
  if (p.length < 2) return null;
  const idx = (m: string) => +m.slice(0, 4) * 12 + +m.slice(5, 7);
  const far = p.slice(1).reduce((best, x) => (Math.abs(idx(x.month) - idx(p[0].month) - 12) < Math.abs(idx(best.month) - idx(p[0].month) - 12) ? x : best));
  return { months: idx(far.month) - idx(p[0].month), value: far.value - p[0].value, pct: p[0].value ? far.value / p[0].value - 1 : 0 };
}

/** Month-end closes of the spot / front series before the curve starts (one point per contract-month step of the axis). */
export function monthEnds(bars: { date: string; close: number | null }[], before: string, n = 12): { month: string; value: number }[] {
  const m = new Map<string, number>();
  for (const b of bars) if (b.close != null && b.date.slice(0, 7) < before) m.set(b.date.slice(0, 7), b.close);
  return [...m].sort(([a], [b]) => a.localeCompare(b)).slice(-n).map(([month, value]) => ({ month, value }));
}

export const addDays = (iso: string, days: number) => new Date(Date.parse(`${iso}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);

// ------------------------------------------------------------------ SEAS: units of the futures

/** Units a quote can be shown in: factor = quote units × factor. Keyed by the root of the security ("RB_F.YF" → RB). */
export const UNITS: Record<string, { quote: string; to: [unit: string, factor: number][] }> = {
  RB: { quote: "gallon", to: [["barrel", 42]] }, HO: { quote: "gallon", to: [["barrel", 42], ["tonne", 42 * 7.45]] },
  CL: { quote: "barrel", to: [["gallon", 1 / 42], ["tonne", 7.33]] }, BZ: { quote: "barrel", to: [["gallon", 1 / 42], ["tonne", 7.53]] },
  WTI: { quote: "barrel", to: [["gallon", 1 / 42], ["tonne", 7.33]] }, BRENT: { quote: "barrel", to: [["gallon", 1 / 42], ["tonne", 7.53]] },
  NG: { quote: "MMBtu", to: [["MWh", 3.412142]] }, TTF: { quote: "MWh", to: [["MMBtu", 1 / 3.412142]] },
  ZC: { quote: "bushel", to: [["tonne", 39.3680], ["60 kg", 39.3680 * 0.06]] }, ZS: { quote: "bushel", to: [["tonne", 36.7437], ["60 kg", 36.7437 * 0.06]] },
  ZW: { quote: "bushel", to: [["tonne", 36.7437]] }, KE: { quote: "bushel", to: [["tonne", 36.7437]] }, ZM: { quote: "short ton", to: [["tonne", 1.102311]] },
  KC: { quote: "pound", to: [["tonne", 2204.6226], ["60 kg", 132.27736]] }, SB: { quote: "pound", to: [["tonne", 2204.6226]] }, CT: { quote: "pound", to: [["tonne", 2204.6226]] },
  ZL: { quote: "pound", to: [["tonne", 2204.6226]] }, OJ: { quote: "pound", to: [["tonne", 2204.6226]] }, LE: { quote: "pound", to: [["arroba (15 kg)", 33.06934]] },
  GF: { quote: "pound", to: [["arroba (15 kg)", 33.06934]] }, HE: { quote: "pound", to: [["tonne", 2204.6226]] }, HG: { quote: "pound", to: [["tonne", 2204.6226]] },
  GC: { quote: "troy ounce", to: [["gram", 1 / 31.1034768]] }, SI: { quote: "troy ounce", to: [["gram", 1 / 31.1034768], ["kilogram", 32.150747]] }, GOLD: { quote: "troy ounce", to: [["gram", 1 / 31.1034768]] },
};
export const unitsOf = (sec: string) => UNITS[rootWord(sec)];
export const unitFactor = (sec: string, unit: string | undefined): number => unitsOf(sec)?.to.find(([u]) => u === unit)?.[1] ?? 1;
/** Yahoo quotes some futures in cents ("USX", "GBX"): the currency the conversion starts from, and the factor into it. */
export const majorCurrency = (cur: string | null | undefined): [string | null, number] =>
  (cur === "USX" ? ["USD", 0.01] : cur === "GBX" || cur === "GBp" ? ["GBP", 0.01] : [cur ?? null, 1]);
