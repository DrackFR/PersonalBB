// BI VIEW without the DOM (tests/bisectorai.test.ts): the worker's answer types (sidecar sectorai.py), the age of a view,
// labels of stances, directions and drop reasons, and the evidence an item cites.

export interface Input { id: string; kind: "K" | "H" | "C" | "M" | "P" | "E" | "D"; text: string; dates: string[] }
export interface Claim { text: string; ids: string[]; direction?: "up" | "down" | "flat"; date?: string | null; why?: string }
export interface SectorView {
  thesis: Claim[]; drivers: Claim[]; risks: Claim[]; catalysts: Claim[]; watch: Claim[];
  valuation: { stance: Stance; text: string; ids: string[] } | null; sentiment: { score: number; ids: string[] } | null;
}
export type Stance = "cheap" | "expensive" | "in_line" | "insufficient_history";
export interface Generated {
  v: number; node: string; lang: string; view: SectorView; kept: number; dropped: number; drops: Record<string, number>; model: string; model_label: string;
  cost: number; at: string; truncated: boolean; inputs: Input[]; counts: Record<string, number>; personal: boolean; note: [string, string]; fixture: boolean; cached?: boolean;
}
export interface Estimate { model: string; label?: string; tokens_est: number; max_output_tokens?: number; usd_max: number; usd_typical: number; inputs: number; disabled?: string }
export interface Multiple {
  key: string; pt: string; en: string; value: number | null; companies: number; hist_n: number; hist_from: string | null; hist_median: number | null;
  hist_min: number | null; hist_max: number | null; pct: number | null; stance: Stance; higher_is_cheaper: boolean; ref: string;
}
export interface SectorData {
  node: { id: string; pt: string; en: string }; lang: string; inputs: Input[]; counts: Record<string, number>; errors: Record<string, string>; personal: boolean; fixture: boolean;
  data: { keydata: any[]; headlines: any[]; companies: any[]; multiples: Multiple[]; kpis: any[]; kpi_table: { keys: any[]; rows: any[] }; events: any[]; deals: any[] };
  view: Generated | null; ai: { state: "ready" | "missing" | "disabled" | "running"; reason?: string; model?: string }; note: [string, string]; note_personal: [string, string] | null;
}

/** "3 min", "5 h", "2 d": how old a view is (never negative). */
export function age(at: string | null | undefined, now: Date = new Date()): string {
  const ms = at ? now.getTime() - Date.parse(at) : NaN;
  if (!Number.isFinite(ms)) return "—";
  const m = Math.max(0, Math.round(ms / 60_000));
  if (m < 60) return `${m} min`;
  const h = Math.round(m / 60);
  return h < 48 ? `${h} h` : `${Math.round(h / 24)} d`;
}

export const STANCE: Record<Stance, [string, string]> = {
  cheap: ["barato vs. o próprio histórico", "cheap vs. its own history"], expensive: ["caro vs. o próprio histórico", "expensive vs. its own history"],
  in_line: ["em linha com o próprio histórico", "in line with its own history"], insufficient_history: ["histórico insuficiente", "insufficient history"],
};
export const ARROW: Record<string, string> = { up: "↑", down: "↓", flat: "→" };
export const KIND_NAME: Record<Input["kind"], [string, string]> = {
  K: ["Key Data", "Key Data"], H: ["Manchete", "Headline"], C: ["Empresa", "Company"], M: ["Múltiplo", "Multiple"], P: ["KPI de release", "Release KPI"],
  E: ["Evento", "Event"], D: ["Negócio (M&A)", "Deal (M&A)"],
};
export const DROP_REASON: Record<string, [string, string]> = {
  no_id: ["sem citação", "no citation"], unknown_id: ["citação inexistente", "unknown citation"], number: ["número fora das fontes", "number not in the sources"],
  date: ["data fora das fontes", "date not in the sources"], kind: ["fonte do tipo errado", "wrong kind of source"], stance: ["leitura diferente dos múltiplos", "reading differs from the multiples"],
  range: ["sentimento fora de 0–100", "sentiment outside 0–100"], empty: ["vazio", "empty"], extra: ["acima do limite", "over the limit"],
};

/** "2 números fora das fontes · 1 sem citação": the drop counts, largest first. */
export function dropsText(drops: Record<string, number>, en: boolean): string {
  return Object.entries(drops).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([k, n]) => `${n} ${(DROP_REASON[k] ?? [k, k])[en ? 1 : 0]}`).join(" · ");
}

/** The inputs an item cites, in its order (unknown ids are never in a checked view, but are skipped anyway). */
export const evidence = (ids: string[], inputs: Input[]): Input[] => ids.map((i) => inputs.find((x) => x.id === i)).filter((x): x is Input => !!x);

/** Sentiment band: the word and the class of the bar. */
export function sentimentBand(score: number): { pt: string; en: string; cls: "up" | "down" | "" } {
  if (score >= 60) return { pt: "positivo", en: "positive", cls: "up" };
  if (score <= 40) return { pt: "negativo", en: "negative", cls: "down" };
  return { pt: "neutro", en: "neutral", cls: "" };
}

/** Rows of the export: one per kept item. */
export function viewRows(v: SectorView, en: boolean): (string | number | null)[][] {
  const out: (string | number | null)[][] = [];
  const sec = (k: keyof SectorView, pt: string, enl: string) => ((v[k] as Claim[]) ?? []).forEach((c) =>
    out.push([en ? enl : pt, c.text + (c.why ? ` — ${c.why}` : ""), c.direction ? ARROW[c.direction] : c.date ?? null, c.ids.join(" ")]));
  sec("thesis", "Tese", "Thesis");
  sec("drivers", "Vetores", "Drivers");
  sec("risks", "Riscos", "Risks");
  sec("catalysts", "Catalisadores", "Catalysts");
  sec("watch", "Acompanhar", "Watch");
  if (v.valuation) out.push([en ? "Valuation" : "Valuation", v.valuation.text, STANCE[v.valuation.stance][en ? 1 : 0], v.valuation.ids.join(" ")]);
  if (v.sentiment) out.push([en ? "Sentiment" : "Sentimento", String(v.sentiment.score), null, v.sentiment.ids.join(" ")]);
  return out;
}
