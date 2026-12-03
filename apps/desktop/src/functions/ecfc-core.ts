// ECFC (Economic Forecasts): the pure logic behind ecfc.ts. Tails, value rounding and display digits, the grid's visible
// lines (sections, expandable rows), the actual / forecast boundary, cell and recession tooltips, the country search and
// the region tree of Browse, the chart series (actual history, composite, each contributor, forecast evolution), the
// export table and the news helpers. No DOM and no format.ts / state.ts: the caller passes the language and a number
// formatter (tests/ecfc-core.test.ts runs this file on its own).

export type Pair = [string, string];
export type Lang = "pt" | "en";
export type Freq = "A" | "Q";
export type Kind = "all" | "private" | "official";
export type CellKind = "actual" | "estimate" | "forecast";
/** Number formatter of the caller (format.ts num): value and decimals to text. */
export type Fmt = (v: number, digits: number) => string;

export interface Cell {
  value: number | null;
  kind: CellKind;
  n?: number | null;
  min?: number | null;
  max?: number | null;
  contributors?: Record<string, number>;
  excluded?: Record<string, { value: number | null; why: string }>;
  notes?: Pair[];
  source?: string;
  why?: Pair;
}
export interface Row {
  id: string;
  label: Pair;
  unit: string;
  digits: number;
  parent: string | null;
  expandable: boolean;
  definition: Pair;
  basis: string;
  series?: string | null;
  cells: Cell[];
}
export interface Section { id: string; label: Pair; rows: Row[] }
export interface Column { key: string; label: string; kind: CellKind }
export interface Contributor {
  id: string; name: string; kind: string; edition?: string | null; as_of?: string | null; url?: string | null;
  has_quarterly?: boolean; stale?: boolean; ingested_at?: string | null; error?: string;
}
export interface Recession {
  value: number | null; unit?: string; kind?: string | null; horizon?: string | null; close?: string | null;
  source?: string | null; url?: string | null; as_of?: string | null; definition?: Pair; alternatives?: Recession[]; why?: Pair;
}
export interface Country {
  iso3: string; iso2: string | null; name: Pair; contributors: string[]; official: number; private: number;
  quarterly: boolean; has_flag: boolean; group: boolean;
}
export interface Grid {
  country: { iso3: string; iso2: string | null; name: Pair };
  freq: Freq; kind: Kind; contributor: string;
  contributors: Contributor[];
  columns: Column[];
  sections: Section[];
  omitted_rows: { id: string; label: Pair; parent: string | null; why: Pair }[];
  recession: Recession | null;
  notes: Pair[];
  sources: Record<string, { name: string; url: string | null; as_of: string | null; edition: string | null; ingested_at?: string | null; stale?: boolean }>;
  source: string;
  errors: Record<string, string>;
  ingested_at: string | null;
  stale: boolean;
  as_of?: string | null;
  fixture?: boolean;
}

/** The language half of a [pt, en] pair. */
export const L = (p: Pair | null | undefined, lang: Lang): string => (p ? (lang === "en" ? p[1] : p[0]) : "");

// ------------------------------------------------------------------ contributors

export const CONTRIBUTOR_IDS = ["imf", "oecd", "ec", "ecb", "fed", "spf", "liv", "ecbspf", "focus", "top5"] as const;
/** Short names, for the grid's tooltips and the chart legend. */
export const SHORT: Record<string, Pair> = {
  imf: ["FMI", "IMF"], oecd: ["OCDE", "OECD"], ec: ["Comissão Europeia", "European Commission"], ecb: ["BCE (staff)", "ECB staff"],
  fed: ["Fed (SEP)", "Fed (SEP)"], spf: ["SPF (Fed da Filadélfia)", "SPF (Philadelphia Fed)"], liv: ["Livingston", "Livingston"],
  ecbspf: ["SPF do BCE", "ECB SPF"], focus: ["Focus (BCB)", "Focus (BCB)"], top5: ["Focus Top 5", "Focus Top 5"], nat: ["dado nacional", "national data"],
};
export const shortName = (id: string, lang: Lang, fallback?: string) => (SHORT[id] ? L(SHORT[id], lang) : fallback ?? id.toUpperCase());

/** Where private forecasts exist at all (free sources): the hint of the Private switch. */
export const PRIVATE_COVERAGE: Pair = ["EUA (SPF, Livingston), zona do euro (SPF do BCE) e Brasil (Focus)", "the US (SPF, Livingston), the euro area (ECB SPF) and Brazil (Focus)"];

// ------------------------------------------------------------------ tails

export interface EcfcState { country: string | null; freq: Freq; kind: Kind; contributor: string }

const FREQ_Q = new Set(["Q", "QUARTERLY", "QTR", "TRI", "TRIMESTRAL"]);
const FREQ_A = new Set(["A", "Y", "YEARLY", "ANNUAL", "ANUAL"]);
const KINDS: Record<string, Kind> = { PRIVATE: "private", PRIVADO: "private", PRIVADOS: "private", OFFICIAL: "official", OFICIAL: "official", OFICIAIS: "official", ALL: "all", TODOS: "all" };
/** Contributor ids that are also country codes (EC = Ecuador): taken as the country when they come first. */
const AMBIGUOUS = new Set(["EC"]);

/** "JPN Q PRIVATE SPF" → state. The country is the words before or between the keywords (a name may have several);
 *  what the tails leave out comes from `dflt` (the saved default view), the contributor only with no tails at all. */
export function parseTails(tails: string[], dflt: Partial<EcfcState> = {}): EcfcState {
  const toks = tails.flatMap((x) => String(x ?? "").trim().split(/\s+/)).filter(Boolean);
  const out: EcfcState = { country: null, freq: dflt.freq ?? "A", kind: dflt.kind ?? "all", contributor: toks.length ? "composite" : dflt.contributor ?? "composite" };
  const words: string[] = [];
  toks.forEach((tok, i) => {
    const u = tok.toUpperCase();
    if (FREQ_Q.has(u)) out.freq = "Q";
    else if (FREQ_A.has(u)) out.freq = "A";
    else if (KINDS[u]) out.kind = KINDS[u];
    else if (u === "COMPOSITE" || u === "COMPOSTO") out.contributor = "composite";
    else if ((CONTRIBUTOR_IDS as readonly string[]).includes(u.toLowerCase()) && !(i === 0 && AMBIGUOUS.has(u))) out.contributor = u.toLowerCase();
    else words.push(tok);
  });
  out.country = words.length ? words.join(" ") : dflt.country ?? null;
  return out;
}

/** State → tails, in the usage's order: "<country> [Q|A] [PRIVATE|OFFICIAL|ALL] [<contributor>]"; a setting that equals
 *  the saved default is left out (A and ALL are written only when the default says otherwise). */
export function toTails(s: EcfcState, dflt: Partial<EcfcState> = {}): string[] {
  const out: string[] = [];
  if (s.country) out.push(s.country.toUpperCase());
  if (s.freq === "Q") out.push("Q");
  else if ((dflt.freq ?? "A") === "Q") out.push("A");
  if (s.kind !== "all") out.push(s.kind.toUpperCase());
  else if ((dflt.kind ?? "all") !== "all") out.push("ALL");
  if (s.contributor && s.contributor !== "composite") out.push(s.contributor.toUpperCase());
  return out;
}

/** The command line of a state ("ECFC JPN Q PRIVATE"). */
export const commandOf = (s: EcfcState, dflt: Partial<EcfcState> = {}) => ["ECFC", ...toTails(s, dflt)].join(" ");

// ------------------------------------------------------------------ numbers

/** Rounded to `digits` half away from zero (as Intl formats), and never "-0": -0.008 at one decimal is 0. */
export function roundTo(v: number | null | undefined, digits: number): number | null {
  if (v === null || v === undefined || !Number.isFinite(v)) return null;
  const r = Math.sign(v) * Number(Math.abs(v).toFixed(Math.max(0, Math.min(10, digits))));
  return r === 0 ? 0 : r;
}

/** Decimals a row's value is shown with: the row's own, but an exchange rate quoted in the tens or more (USDJPY 153.81)
 *  keeps two and one below 20 (EURUSD 1.0850, USDBRL 5.2500) four. */
export function displayDigits(row: Pick<Row, "id" | "digits">, v: number | null | undefined): number {
  if (row.id === "fx" && v !== null && v !== undefined) return Math.abs(v) >= 20 ? 2 : 4;
  return Number.isFinite(row.digits) ? row.digits : 1;
}

/** A cell's text: the value at the row's decimals, "—" when missing. */
export function cellText(row: Pick<Row, "id" | "digits">, v: number | null | undefined, fmt: Fmt): string {
  const d = displayDigits(row, v);
  const r = roundTo(v, d);
  return r === null ? "—" : fmt(r, d);
}

// ------------------------------------------------------------------ grid lines

export type GridLine =
  | { type: "sec"; id: string; label: Pair }
  | { type: "row"; row: Row; depth: number; open: boolean; kids: number; last: boolean };

/** Rows expanded the first time (as the reference screen: CPI open on Core CPI, GDP closed). */
export const DEFAULT_OPEN = ["cpi"];

/** Sections and their rows as shown: a child follows its parent and shows only while the parent is open. */
export function gridLines(sections: Section[], open: ReadonlySet<string>): GridLine[] {
  const out: GridLine[] = [];
  for (const s of sections) {
    if (!s.rows.length) continue;
    out.push({ type: "sec", id: s.id, label: s.label });
    const ids = new Set(s.rows.map((r) => r.id));
    const kidsOf = (id: string) => s.rows.filter((r) => r.parent === id);
    for (const r of s.rows) {
      if (r.parent && ids.has(r.parent)) continue; // drawn under its parent
      const kids = kidsOf(r.id);
      const isOpen = open.has(r.id) && kids.length > 0;
      out.push({ type: "row", row: r, depth: 0, open: isOpen, kids: kids.length, last: false });
      if (isOpen) kids.forEach((k, i) => out.push({ type: "row", row: k, depth: 1, open: false, kids: 0, last: i === kids.length - 1 }));
    }
  }
  return out;
}

/** Every indicator row of the grid, in order (children after their parent). */
export const allRows = (sections: Section[]): Row[] => sections.flatMap((s) => s.rows);

/** Index of the first column that is not actual (where the forecast divider goes); -1 when every column is actual. */
export function firstForecast(columns: Column[]): number {
  return columns.findIndex((c) => c.kind !== "actual");
}

/** The grid without its trailing columns that have no value in any row (a quarter no contributor reaches yet), so the
 *  table does not end on a column of "—". Kept when every forecast column is empty (an empty private composite: the
 *  empty columns are the message, and the notes say why). */
export function trimEmptyTail<G extends Pick<Grid, "columns" | "sections">>(g: G): G {
  const rows = allRows(g.sections);
  const filled = (i: number) => rows.some((r) => r.cells[i]?.value != null);
  let n = g.columns.length;
  while (n > 0 && g.columns[n - 1].kind !== "actual" && !filled(n - 1)) n--;
  const ff = firstForecast(g.columns);
  if (n === g.columns.length || (ff >= 0 && n <= ff)) return g;
  return { ...g, columns: g.columns.slice(0, n) };
}

/** The selectable row after / before `id` among the shown lines (↑ / ↓). */
export function stepRow(lines: GridLine[], id: string | null, delta: number): string | null {
  const rows = lines.filter((l): l is Extract<GridLine, { type: "row" }> => l.type === "row").map((l) => l.row.id);
  if (!rows.length) return null;
  const i = id ? rows.indexOf(id) : -1;
  if (i < 0) return rows[delta > 0 ? 0 : rows.length - 1];
  return rows[Math.max(0, Math.min(rows.length - 1, i + delta))];
}

// ------------------------------------------------------------------ definitions and tooltips

export const BASIS: Record<string, Pair> = {
  avg: ["média anual", "annual average"], q4q4: ["4º tri sobre 4º tri", "Q4 over Q4"], decdec: ["dezembro sobre dezembro", "December over December"],
  q4: ["média do 4º tri", "Q4 average"], eop: ["fim de período", "end of period"], ann: ["valor anual", "annual value"],
  yoy: ["sobre o mesmo tri do ano anterior", "over the same quarter a year earlier"], qoq: ["sobre o tri anterior", "over the previous quarter"],
  saar: ["sobre o tri anterior, anualizado", "over the previous quarter, annualised"], qavg: ["média do tri", "quarter average"], q: ["valor trimestral", "quarterly value"],
};
const FLAGS: Record<string, Pair> = {
  pce: ["inflação PCE, não CPI", "PCE inflation, not CPI"],
  technical: ["premissa técnica (taxa constante)", "technical assumption (rate held constant)"],
  dbgg: ["dívida bruta no conceito do BCB (≈13 p.p. abaixo do FMI)", "gross debt in the BCB concept (≈13 pp below the IMF's)"],
  mkt: ["premissa de mercado", "market-based assumption"],
};

/** Why a contributor's value stays out of the composite: "basis:q4q4" → "another definition: Q4 over Q4". */
export function whyText(code: string, lang: Lang): string {
  if (code.startsWith("basis:")) {
    const b = BASIS[code.slice(6)];
    return `${lang === "en" ? "another definition" : "outra definição"}: ${b ? L(b, lang) : code.slice(6)}`;
  }
  return FLAGS[code] ? L(FLAGS[code], lang) : code;
}

export const KIND_LABEL: Record<CellKind, Pair> = {
  actual: ["Realizado", "Actual"],
  estimate: ["Estimativa (período encerrado, dado ainda não publicado)", "Estimate (period over, data not published yet)"],
  forecast: ["Previsão", "Forecast"],
};

/** Name of a contributor for tooltips: its short name, or the worker's name for an id this file does not know. */
export function nameOf(id: string, contributors: Contributor[], lang: Lang): string {
  const c = contributors.find((x) => x.id === id);
  return SHORT[id] ? L(SHORT[id], lang) : c?.name ?? id.toUpperCase();
}

/** The hover text of a grid cell: period, kind, value (composite with n and range, or the actual's source), each
 *  contributor's value, the excluded ones and why, the cell's notes, and the reason when the value is missing. */
export function cellTip(row: Row, col: Column, cell: Cell, g: Pick<Grid, "contributors" | "contributor">, lang: Lang, fmt: Fmt): string {
  const en = lang === "en";
  const v = (x: number | null | undefined) => cellText(row, x, fmt);
  const lines = [`${L(row.label, lang)} · ${col.label}`, L(KIND_LABEL[cell.kind] ?? KIND_LABEL.forecast, lang)];
  if (cell.value === null || cell.value === undefined) {
    lines.push(`${en ? "No value" : "Sem valor"}: ${cell.why ? L(cell.why, lang) : en ? "not published" : "não publicado"}`);
  } else if (cell.kind === "actual") {
    lines.push(`${en ? "Value" : "Valor"}: ${v(cell.value)}`);
    if (cell.source) lines.push(`${en ? "Source" : "Fonte"}: ${nameOf(cell.source, g.contributors, lang)}`);
  } else if (g.contributor && g.contributor !== "composite") {
    lines.push(`${nameOf(g.contributor, g.contributors, lang)}: ${v(cell.value)}`);
  } else {
    const range = cell.min !== null && cell.min !== undefined && cell.max !== null && cell.max !== undefined && cell.n && cell.n > 1
      ? ` · ${en ? "range" : "faixa"} ${v(cell.min)} – ${v(cell.max)}` : "";
    lines.push(`${en ? "Composite (median)" : "Composto (mediana)"}: ${v(cell.value)} · n = ${cell.n ?? 0}${range}`);
  }
  const cs = Object.entries(cell.contributors ?? {});
  if (cs.length && !(g.contributor && g.contributor !== "composite")) cs.forEach(([id, x]) => lines.push(`  ${nameOf(id, g.contributors, lang)}: ${v(x)}`));
  const ex = Object.entries(cell.excluded ?? {});
  if (ex.length) {
    lines.push(en ? "Out of the composite:" : "Fora do composto:");
    ex.forEach(([id, x]) => lines.push(`  ${nameOf(id, g.contributors, lang)}: ${v(x.value)} (${whyText(x.why, lang)})`));
  }
  for (const n of cell.notes ?? []) lines.push(`• ${L(n, lang)}`);
  lines.push(`${en ? "Definition" : "Definição"}: ${L(row.definition, lang)}`);
  if (cell.kind !== "actual" && (cs.length || ex.length)) lines.push(en ? "Click: every contributor's value" : "Clique: o valor de cada contribuinte");
  return lines.join("\n");
}

/** The rows of the cell popup: each contributor with its value, the excluded ones greyed with the reason. */
export interface PopLine { id: string; name: string; kind: string; edition: string; value: number | null; used: boolean; why: string }
export function popLines(cell: Cell, contributors: Contributor[], lang: Lang): PopLine[] {
  const meta = (id: string) => contributors.find((c) => c.id === id);
  const kindOrder = (k: string) => (k === "official" ? 0 : k === "private" ? 1 : 2);
  const used = Object.entries(cell.contributors ?? {}).map(([id, value]) => ({ id, name: nameOf(id, contributors, lang), kind: meta(id)?.kind ?? "", edition: meta(id)?.edition ?? "", value, used: true, why: "" }));
  const out = Object.entries(cell.excluded ?? {}).map(([id, x]) => ({ id, name: nameOf(id, contributors, lang), kind: meta(id)?.kind ?? "", edition: meta(id)?.edition ?? "", value: x.value, used: false, why: whyText(x.why, lang) }));
  const order = (a: PopLine, b: PopLine) => kindOrder(a.kind) - kindOrder(b.kind) || CONTRIBUTOR_IDS.indexOf(a.id as never) - CONTRIBUTOR_IDS.indexOf(b.id as never);
  return [...used.sort(order), ...out.sort(order)];
}

// ------------------------------------------------------------------ recession

const REC_KIND: Record<string, Pair> = {
  model: ["modelo", "model"], market: ["mercado de previsão", "prediction market"], survey: ["pesquisa", "survey"],
};

/** "12.4%" and its tooltip (source and kind, definition, horizon, as of, the alternatives), or "—" and the reason. */
export function recessionView(rec: Recession | null | undefined, lang: Lang, fmt: Fmt): { text: string; tip: string; missing: boolean } {
  const en = lang === "en";
  if (!rec || rec.value === null || rec.value === undefined) {
    const why = rec?.why ? L(rec.why, lang) : en ? "no source for this country" : "sem fonte para este país";
    return { text: "—", tip: `${en ? "Probability of recession" : "Probabilidade de recessão"}: —\n${why}`, missing: true };
  }
  const pctOf = (x: number | null | undefined) => (x === null || x === undefined ? "—" : `${fmt(roundTo(x, 1) ?? 0, 1)}%`);
  const lines = [`${en ? "Probability of recession" : "Probabilidade de recessão"}: ${pctOf(rec.value)}`];
  const kindTxt = rec.kind ? (REC_KIND[rec.kind] ? L(REC_KIND[rec.kind], lang) : rec.kind) : "";
  const said = kindTxt && fold(rec.source ?? "").includes(fold(kindTxt));
  lines.push(`${en ? "Source" : "Fonte"}: ${rec.source ?? "—"}${kindTxt && !said ? ` (${kindTxt})` : ""}`);
  if (rec.definition) lines.push(`${en ? "Definition" : "Definição"}: ${L(rec.definition, lang)}`);
  if (rec.horizon) lines.push(`${en ? "Horizon" : "Horizonte"}: ${rec.horizon}`);
  if (rec.as_of) lines.push(`${en ? "As of" : "Data-base"}: ${rec.as_of}`);
  if (rec.close) lines.push(`${en ? "Market closes" : "Mercado fecha em"}: ${rec.close}`);
  if (rec.kind === "model") lines.push(en ? "A model's estimate, not a forecast by economists." : "Estimativa de modelo, não previsão de economistas.");
  if (rec.kind === "market") lines.push(en ? "A market price read as a probability (not a survey)." : "Preço de mercado lido como probabilidade (não é pesquisa).");
  for (const a of rec.alternatives ?? []) {
    lines.push(`${en ? "Also" : "Também"}: ${a.source ?? "—"} ${pctOf(a.value)}${a.horizon ? ` (${a.horizon})` : ""}`);
  }
  return { text: pctOf(rec.value), tip: lines.join("\n"), missing: false };
}

// ------------------------------------------------------------------ countries

export const fold = (s: string) => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/\s+/g, " ").trim();

/** Euro-area spellings the worker accepts (EMU). */
const EMU_ALIASES = new Set(["emu", "ea", "ez", "euro", "ea20", "u2", "eur", "euro area", "eurozone", "zona do euro", "zona euro"]);
const WLD_ALIASES = new Set(["wld", "world", "mundo", "global", "w"]);

/** Countries matching what was typed, best first: code, then name start, then a word start, then anywhere. */
export function searchCountries(list: Country[], text: string, limit = 12): Country[] {
  const q = fold(text);
  if (!q) return list.slice(0, limit);
  const score = (c: Country) => {
    if (c.iso3.toLowerCase() === q || (c.iso2 ?? "").toLowerCase() === q) return 0;
    if ((c.iso3 === "EMU" && EMU_ALIASES.has(q)) || (c.iso3 === "WLD" && WLD_ALIASES.has(q))) return 0;
    const names = [fold(c.name[0]), fold(c.name[1])];
    if (names.some((n) => n === q)) return 0;
    if (names.some((n) => n.startsWith(q))) return 1;
    if (names.some((n) => n.split(/[\s-]+/).some((w) => w.startsWith(q)))) return 2;
    if (names.some((n) => n.includes(q))) return 3;
    return 9;
  };
  return list.map((c) => ({ c, s: score(c) })).filter((x) => x.s < 9)
    .sort((a, b) => a.s - b.s || b.c.contributors.length - a.c.contributors.length || a.c.name[1].localeCompare(b.c.name[1]))
    .slice(0, limit).map((x) => x.c);
}

/** The country a typed text names unambiguously (a code, a full name, an alias, or the only good match); null otherwise. */
export function resolveCountry(list: Country[], text: string): Country | null {
  const hits = searchCountries(list, text, 3);
  if (!hits.length) return null;
  const q = fold(text);
  const exact = (c: Country) => c.iso3.toLowerCase() === q || (c.iso2 ?? "").toLowerCase() === q || fold(c.name[0]) === q || fold(c.name[1]) === q
    || (c.iso3 === "EMU" && EMU_ALIASES.has(q)) || (c.iso3 === "WLD" && WLD_ALIASES.has(q));
  if (exact(hits[0])) return hits[0];
  const starts = hits.filter((c) => fold(c.name[0]).startsWith(q) || fold(c.name[1]).startsWith(q));
  return starts.length >= 1 && q.length >= 3 ? starts[0] : null;
}

/** Regions of Browse (the IMF's grouping); a code missing here goes to "Other". */
export const REGIONS: { id: string; label: Pair; codes: string }[] = [
  { id: "AME", label: ["Américas", "Americas"], codes: "ATG ARG ABW BHS BRB BLZ BOL BRA CAN CHL COL CRI CUB DMA DOM ECU SLV GRD GTM GUY HTI HND JAM MEX NIC PAN PRY PER PRI KNA LCA VCT SUR TTO USA URY VEN" },
  { id: "EUR", label: ["Europa", "Europe"], codes: "ALB AND AUT BLR BEL BIH BGR HRV CYP CZE DNK EST FIN FRA DEU GRC HUN ISL IRL ITA XKX LVA LTU LUX MLT MDA MNE NLD MKD NOR POL PRT ROU RUS SMR SRB SVK SVN ESP SWE CHE TUR UKR GBR" },
  { id: "ASP", label: ["Ásia e Pacífico", "Asia & Pacific"], codes: "AUS BGD BTN BRN KHM CHN FJI HKG IND IDN JPN KIR KOR LAO MAC MYS MDV MHL FSM MNG MMR NRU NPL NZL PLW PNG PHL WSM SGP SLB LKA TWN THA TLS TON TUV VUT VNM" },
  { id: "MCA", label: ["Oriente Médio e Ásia Central", "Middle East & Central Asia"], codes: "AFG ARM AZE BHR DJI DZA EGY GEO IRN IRQ ISR JOR KAZ KWT KGZ LBN LBY MRT MAR OMN PAK PSE QAT SAU SOM SDN SYR TJK TUN TKM ARE UZB YEM" },
  { id: "SSA", label: ["África Subsaariana", "Sub-Saharan Africa"], codes: "AGO BEN BWA BFA BDI CPV CMR CAF TCD COM COD COG CIV GNQ ERI SWZ ETH GAB GMB GHA GIN GNB KEN LSO LBR MDG MWI MLI MUS MOZ NAM NER NGA RWA STP SEN SYC SLE ZAF SSD TZA TGO UGA ZMB ZWE" },
];
const REGION_OF = new Map(REGIONS.flatMap((r) => r.codes.split(" ").map((c) => [c, r.id] as const)));
export const regionOf = (iso3: string) => REGION_OF.get(iso3) ?? "OTH";

export interface BrowseGroup { id: string; label: Pair; countries: Country[] }
/** Browse's tree: aggregates (world, euro area) first, then the regions, each by name. */
export function browseTree(list: Country[], lang: Lang): BrowseGroup[] {
  const byName = (a: Country, b: Country) => L(a.name, lang).localeCompare(L(b.name, lang), lang === "en" ? "en" : "pt");
  const groups: BrowseGroup[] = [{ id: "AGG", label: ["Mundo e agregados", "World & aggregates"], countries: list.filter((c) => c.group) }];
  for (const r of REGIONS) groups.push({ id: r.id, label: r.label, countries: list.filter((c) => !c.group && regionOf(c.iso3) === r.id).sort(byName) });
  groups.push({ id: "OTH", label: ["Outros", "Other"], countries: list.filter((c) => !c.group && regionOf(c.iso3) === "OTH").sort(byName) });
  return groups.filter((g) => g.countries.length);
}

/** The largest economies, for the quick list of the Country/Region/World pick. */
export const MAJOR = ["USA", "CHN", "JPN", "DEU", "IND", "GBR", "FRA", "ITA", "BRA", "CAN", "KOR", "RUS", "AUS", "ESP", "MEX", "IDN", "TUR", "SAU", "ARG", "ZAF"];

// ------------------------------------------------------------------ chart

export interface Pt { time: string; value: number }

/** A period key to a chart date: a year at mid-year ("2024" → 2024-07-01), a quarter at its middle month
 *  ("2024Q3" → 2024-08-15), a date kept; null for anything else. */
export function periodTime(key: string): string | null {
  const k = String(key ?? "").trim();
  if (/^\d{4}$/.test(k)) return `${k}-07-01`;
  const q = /^(\d{4})-?Q([1-4])$/i.exec(k);
  if (q) return `${q[1]}-${String(Number(q[2]) * 3 - 1).padStart(2, "0")}-15`;
  if (/^\d{4}-\d{2}-\d{2}$/.test(k)) return k;
  if (/^\d{4}-\d{2}$/.test(k)) return `${k}-15`;
  return null;
}

/** Points sorted by time, one per time (the last given wins), finite values only. */
export function series(points: { time: string | null; value: number | null | undefined }[]): Pt[] {
  const m = new Map<string, number>();
  for (const p of points) if (p.time && p.value !== null && p.value !== undefined && Number.isFinite(p.value)) m.set(p.time, p.value);
  return [...m.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([time, value]) => ({ time, value }));
}

export interface ChartSet { actual: Pt[]; composite: Pt[]; contributors: { id: string; points: Pt[] }[] }

/** The "96) Chart" lines of a row: the actual history (the history route's, then the grid's own actual cells over it),
 *  the composite of the non-actual columns joined to the last actual point, and each contributor's latest values. */
export function chartSeries(row: Row, columns: Column[], historyActual: { date: string; value: number | null }[] = []): ChartSet {
  const gridActual = columns.map((c, i) => ({ c, cell: row.cells[i] })).filter((x) => x.cell && x.cell.kind === "actual");
  const actual = series([...historyActual.map((p) => ({ time: periodTime(p.date), value: p.value })), ...gridActual.map((x) => ({ time: periodTime(x.c.key), value: x.cell.value }))]);
  const ahead = columns.map((c, i) => ({ c, cell: row.cells[i] })).filter((x) => x.cell && x.cell.kind !== "actual");
  const comp = series(ahead.map((x) => ({ time: periodTime(x.c.key), value: x.cell.value })));
  const last = actual[actual.length - 1];
  const composite = comp.length && last && last.time < comp[0].time ? [last, ...comp] : comp;
  const ids: string[] = [];
  for (const x of ahead) for (const id of Object.keys(x.cell.contributors ?? {})) if (!ids.includes(id)) ids.push(id);
  ids.sort((a, b) => CONTRIBUTOR_IDS.indexOf(a as never) - CONTRIBUTOR_IDS.indexOf(b as never));
  const contributors = ids.map((id) => ({ id, points: series(ahead.map((x) => ({ time: periodTime(x.c.key), value: x.cell.contributors?.[id] ?? null }))) }))
    .filter((c) => c.points.length);
  return { actual, composite, contributors };
}

export interface HistForecast { id: string; name: string; kind: string; target: string; points: { date: string; value: number | null }[] }

/** Target years the history route has forecast paths for, oldest first. */
export const targetsOf = (fc: HistForecast[]) => [...new Set(fc.map((f) => f.target))].sort();

/** "Forecast evolution" for one target: each contributor's forecast by publication date. */
export function evolution(fc: HistForecast[], target: string): { id: string; name: string; kind: string; points: Pt[] }[] {
  return fc.filter((f) => f.target === target)
    .map((f) => ({ id: f.id, name: f.name, kind: f.kind, points: series(f.points.map((p) => ({ time: periodTime(p.date), value: p.value }))) }))
    .filter((f) => f.points.length);
}

// ------------------------------------------------------------------ export

const KIND_TAG: Record<CellKind, string> = { actual: "A", estimate: "E", forecast: "F" };

/** The grid as a table for CSV / clipboard: sections as their own rows, every indicator with its values (A / E / F in
 *  the header says which columns are actual, estimate or forecast). */
export function exportTable(g: Pick<Grid, "columns" | "sections">, lang: Lang): { header: string[]; rows: (string | number | null)[][] } {
  const header = [lang === "en" ? "Indicator" : "Indicador", ...g.columns.map((c) => `${c.label} (${KIND_TAG[c.kind] ?? "F"})`)];
  const rows: (string | number | null)[][] = [];
  for (const s of g.sections) {
    if (!s.rows.length) continue;
    rows.push([L(s.label, lang)]);
    for (const r of s.rows) rows.push([`${r.parent ? "  " : ""}${L(r.label, lang)}`, ...g.columns.map((_, i) => r.cells[i]?.value ?? null)]);
  }
  return { header, rows };
}

// ------------------------------------------------------------------ news

/** How the English press names an economy when it differs from the list's name. */
const PRESS_NAME: Record<string, string> = { USA: "US", GBR: "UK", EMU: "euro zone", WLD: "global", KOR: "South Korea", ARE: "UAE", RUS: "Russia", CZE: "Czech" };
/** The English search for a country's economy news ("Japan economy forecast", "US economy forecast"). */
export const newsQuery = (nameEn: string, iso3 = "") => `${PRESS_NAME[iso3] ?? nameEn} economy forecast`;

/** A feed's source name, short: "Reuters on MSN" → "Reuters". */
export const shortSource = (s: string | null | undefined) => String(s ?? "").replace(/\s+on MSN$/i, "").replace(/^www\./i, "").trim().slice(0, 22);

export interface Headline { key: string; title: string; url: string | null; publisher: string; published_at: string | null; summary?: string | null }

/** Lists of headlines merged: one per title (accents and case ignored), newest first. */
export function mergeNews(lists: Headline[][], limit = 30): Headline[] {
  const seen = new Set<string>();
  const all = lists.flat().filter((h) => h && h.title);
  all.sort((a, b) => String(b.published_at ?? "").localeCompare(String(a.published_at ?? "")));
  const out: Headline[] = [];
  for (const h of all) {
    const k = fold(h.title).replace(/[^a-z0-9 ]/g, "");
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(h);
    if (out.length >= limit) break;
  }
  return out;
}

/** "04/23" (en, month first) or "23/04" (pt) in the time zone given; "" when the date does not parse. */
export function shortDate(iso: string | null | undefined, lang: Lang, tz?: string): string {
  if (!iso) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(iso)) return lang === "en" ? `${iso.slice(5, 7)}/${iso.slice(8, 10)}` : `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: tz, month: "2-digit", day: "2-digit" }).formatToParts(d);
  const m = parts.find((p) => p.type === "month")?.value ?? "", dd = parts.find((p) => p.type === "day")?.value ?? "";
  return lang === "en" ? `${m}/${dd}` : `${dd}/${m}`;
}
