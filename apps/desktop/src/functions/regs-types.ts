// Shapes of the REGS worker routes (sidecar/src/personalbb_worker/regs.py; contract in docs/regs.md). Types only:
// imported by regs.ts, regs-core.ts and regsreader.ts. Labels are [pt, en] pairs.

export type Pair = [pt: string, en: string];
export type Region = "BR" | "AMER" | "EU" | "UK" | "APAC" | "GLOBAL";
export type DocType = "proposal" | "consultation" | "final" | "guidance" | "enforcement" | "speech" | "report" | "legislation" | "decision" | "notice" | "press";
export type Stage = "open" | "closed" | "proposed" | "adopted" | "in_force";
export type TextPolicy = "show" | "brief" | "none";

/** One regulatory item (an official publication) as the list routes return it. */
export interface RegItem {
  key: string;                 // 20 hex chars
  title: string;
  summary: string | null;      // the feed's own lead, ≤ 300 characters
  url: string;                 // the publication's page on the regulator's site
  doc_url: string | null;      // the official document (PDF/HTML) when different from url
  regulator: string;           // code: SEC, ESMA, FCA, CVM, BCB…
  publisher: string;           // full name of the regulator
  feed: string;                // feed id
  feed_name: string;           // feed name ("Consultation papers")
  jurisdiction: string;        // US, EU, UK, BR, SG…, GLOBAL
  region: Region;
  type: DocType;
  stage: Stage | null;
  areas: string[];             // policy-area ids (meta.areas)
  ref: string | null;          // reference number (File No. S7-2026-40, CP26/12, Resolução CVM 230)
  comment_close: string | null;  // YYYY-MM-DD
  effective_on: string | null;   // YYYY-MM-DD
  published_at: string | null;   // ISO UTC
  first_seen: string;            // ISO UTC
  updated_at: string | null;
  significant: boolean;
  lang: string | null;
  licence: string;
  text: TextPolicy;
  score?: number;              // importance (sort=rank, spotlight)
  why?: Pair[];                // reasons of the importance score (spotlight)
}

/** The full item (GET /api/regs/item/<key>). */
export interface RegItemFull extends RegItem {
  abstract: string | null;     // official abstract (text = "show" feeds only), ≤ 2000 characters
  extra: Record<string, unknown>;  // agencies, docket_ids, cfr, rin, action, status… as the source gives them
}

/** A press story about regulation (TOP Regulation News). Story-shaped for storyreader.openStory. */
export interface PressRow {
  key: string;
  title: string;
  url: string | null;
  summary: string | null;
  publisher: string;
  code: string;                // outlet code shown in the source column (RTRS, FT, VE…)
  group: string;               // news-core Story group ("press", "trade"…)
  kind: string;
  published_at: string | null;
  collected_at: string | null;
  outlets: number;
  others: { publisher: string; title: string; url?: string | null }[];
  tickers: string[];
  topics: string[];
  cats: string[];
  regulators: string[];        // regulator codes the story names
  areas: string[];
  score: number;
  source: "bi" | "news";
}

export interface RegsMeta {
  regions: Record<Region, Pair>;
  jurisdictions: Record<string, { label: Pair; region: Region }>;
  types: Record<DocType, Pair>;
  areas: Record<string, Pair>;
  stages: Record<Stage, Pair>;
  // feeds 0: a code only the stored items carry (CMN in the BCB feed); aliases: every publisher name its items show
  regulators: Record<string, { name: string; jurisdiction: string; region: Region; feeds: number; aliases?: string[] }>;
}

export interface Collecting { done: number; total: number }

export interface RegsHome {
  as_of: string | null;
  collecting: Collecting | null;
  top: PressRow[];                                  // ≤ 8
  regions: Record<Region, RegItem[]>;               // ≤ 3 each, newest first
  spotlight: RegItem | null;                        // with score + why
  deadlines: RegItem[];                             // open for comment, soonest first, ≤ 6
  effective: RegItem[];                             // entering into force soon, ≤ 4
  areas: { id: string; n: number }[];               // last 30 days, most active first, ≤ 10
  stats: { items_7d: number; items_total: number; regulators: number; feeds_ok: number; feeds_total: number; mirrors: number };
  subs: { id: string; name: string; new: number }[];  // personal (empty for the assistant without permission)
}

export type Facets = Partial<Record<"region" | "jurisdiction" | "regulator" | "type" | "area" | "stage" | "year", Record<string, number>>>;

export interface RegsList {
  items: RegItem[];
  total: number;
  facets?: Facets;
  window_days: number | null;
  as_of: string | null;
  collecting: Collecting | null;
}

export interface RegsNews { items: PressRow[]; as_of: string | null; hours: number }

export interface RegsDetail {
  item: RegItemFull;
  related: RegItem[];          // same reference/docket first, then same regulator + area
  coverage: PressRow[];        // press stories that name the regulator and share key words
}

export interface DocBlock { id: string; text: string; h?: number; page?: number }

export interface RegsDoc {
  url: string | null;
  source?: string;
  kind?: string;               // html | pdf | txt
  blocks?: DocBlock[];         // only when show is true
  chars?: number;
  fetched_at?: string | null;
  licence?: string;
  show?: boolean;              // the text may be shown in the app (text = "show")
  viewable?: boolean;          // DOCV can open the document (canView on the worker side)
  note?: Pair | null;
  unavailable?: Pair;          // why there is no text (licence, host not allowed, extraction failed)
}

export interface Brief {
  headline?: string;
  summary: string;
  context: string;
  changes: string[];
  affected: string[];
  dates: { label: string; date: string | null }[];
  next_steps: string;
}

export interface BriefAnswer {
  brief?: Brief;
  basis?: "document" | "abstract" | "lead";
  source?: { url: string | null; chars: number; truncated: boolean };
  model?: string;
  cost?: number;
  cached?: boolean;
  generated_at?: string;
  note?: string;
  disabled?: string;           // no key / no consent: the reason
}

export interface CalendarAnswer { today: string; deadlines: RegItem[]; effective: RegItem[] }

export interface MatrixAnswer {
  days: number;
  by: "jurisdiction" | "region";
  rows: { id: string; label: Pair; total: number }[];
  cols: { id: string; label: Pair; total: number }[];
  cells: Record<string, number>;   // "<row>|<col>"
  total: number;
}

export interface SubQuery { q?: string; region?: string[]; jur?: string[]; reg?: string[]; type?: string[]; area?: string[] }

export interface Sub {
  id: string;
  name: string;
  query: SubQuery;
  created_at: string;
  seen_at: string | null;
  new: number;
  total: number;
  latest: RegItem[];           // ≤ 3
}

export interface FeedRow {
  id: string; regulator: string; publisher: string; name: string; url: string; region: Region; jurisdiction: string;
  parser: string; poll: number; licence: string; text: TextPolicy; core: boolean; enabled: boolean; mirror: boolean;
  last_ok: string | null; last_error: string | null; last_count: number | null; items: number; fails: number;
}

export interface FeedsAnswer { feeds: FeedRow[]; polling: boolean; as_of: string | null }
