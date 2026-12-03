// Pure logic of AIOD (automated security summary): the payload shape of /api/aiod/<ticker>, the text and Markdown
// exports, the note story Save as Note keeps in storynotes, the "Data generated at …" line and the short source names.
// No DOM here: tests/aiod.test.ts runs it in node.
import type { Story } from "./news-core";

export type Lang = "pt" | "en";
/** A piece of a sentence; `cmd` makes it a link that runs a function ("AAPL.US CHART 1Y"). */
export interface Run { t: string; cmd?: string | null; fn?: string | null }
export type Para = Run[];
export interface Render { headline: string; lead: Para; session: Para[]; insights: Para[]; lang: Lang; text: string }
export interface Src { pt: string; en: string; source: string | null; as_of: string | null }
export interface Bi { pt: string; en: string }
export interface PartError extends Bi { part: string; error: string }
export interface AiSent { text: string; cites: string[]; unsupported: boolean }
export interface AiNote { disabled?: string; paragraph?: AiSent[]; facts?: { id: string; text: string }[]; model?: string; cost?: number | null; at?: string; cached?: boolean; note?: string }
export interface Payload {
  ticker: string; label: string; name: string | null; short: string; market: "US" | "B3"; currency: string;
  phase: "pre" | "open" | "after" | "closed"; session_date: string; generated_at: string;
  facts: Record<string, any>; render: Record<Lang, Render>; related: any[]; sources: Src[]; errors: PartError[]; notes: Bi[];
  fixture: boolean; source: string | null; cached_at?: string; stale?: boolean;
  ai_note?: Partial<Record<Lang, AiNote | null>>; ai_key?: boolean;
}

export const plain = (p: Para): string => p.map((r) => r.t).join("");

const INSIGHTS: Record<Lang, string> = { pt: "Panorama de mercado", en: "Market Insights" };
export const insightsTitle = (lang: Lang) => INSIGHTS[lang];

/** Headline, lead, bullets, related headlines and insights as plain text (copy, e-mail, note, export). */
export function plainText(r: Render, related: { title?: string | null }[] = []): string {
  const out = [r.headline, "", plain(r.lead)];
  if (r.session.length) out.push("", ...r.session.map((p) => `• ${plain(p)}`));
  const rel = related.map((s) => (s.title ?? "").trim()).filter(Boolean);
  if (rel.length) out.push("", ...rel);
  if (r.insights.length) out.push("", INSIGHTS[r.lang], ...r.insights.map((p) => `• ${plain(p)}`));
  return out.join("\n");
}

const mdEsc = (s: string) => s.replace(/([\\`*_[\]#|])/g, "\\$1");

/** The same as Markdown: the headline as a heading, links kept as `code` mnemonics, related headlines as links. */
export function markdown(r: Render, related: { title?: string | null; url?: string | null }[], label: string): string {
  const para = (p: Para) => p.map((x) => (x.cmd ? `${mdEsc(x.t)} (\`${x.cmd}\`)` : mdEsc(x.t))).join("");
  const out = [`### ${mdEsc(r.headline)}`, "", `*${mdEsc(label)}*`, "", para(r.lead)];
  if (r.session.length) out.push("", ...r.session.map((p) => `- ${para(p)}`));
  const rel = related.filter((s) => (s.title ?? "").trim());
  if (rel.length) out.push("", ...rel.map((s) => (s.url && /^https?:\/\//i.test(s.url) ? `- [${mdEsc(s.title!.trim())}](${s.url})` : `- ${mdEsc(s.title!.trim())}`)));
  if (r.insights.length) out.push("", `**${INSIGHTS[r.lang]}**`, "", ...r.insights.map((p) => `- ${para(p)}`));
  return out.join("\n");
}

/** The synthetic link a saved summary is kept under in storynotes: one note thread per security and session. */
export const noteUrl = (d: Pick<Payload, "ticker" | "session_date">) => `pbb:aiod:${d.ticker}:${d.session_date}`;

/** The story shape storynotes / notesDialog read, for the summary in `lang`. */
export function noteStory(d: Payload, lang: Lang): Story {
  const r = d.render[lang];
  const url = noteUrl(d);
  return {
    key: url, source: "aiod", publisher: "AIOD", code: "AIOD", group: "research", kind: "aiod", title: r.headline, url,
    summary: plain(r.lead), published_at: d.generated_at, latest: d.generated_at, topics: [], cats: [], tickers: [d.ticker],
    others: [], outlets: 1, regions: [d.market === "US" ? "NA" : "BR"], lang,
  };
}

/** Short names of the sources behind the text ("Yahoo Finance", "FINRA", "TradingView", "brapi"), without
 *  parentheses or duplicates, in order of first appearance. */
export function sourceNames(sources: Pick<Src, "source">[]): string[] {
  const out: string[] = [];
  for (const s of sources) {
    for (const part of (s.source ?? "").replace(/\s*\([^)]*\)/g, "").split(/\s*(?:\+|,)\s*/)) {
      const n = part.replace(/\s+consolidated short interest$/i, "").replace(/\s+—.*$/, "").trim();
      if (n && !out.includes(n)) out.push(n);
    }
  }
  return out;
}

/** "Dados gerados às 08:06 (GMT-3) com as fontes ativas: …" / "Data generated at 08:06 AM EST from your active sources: …". */
export function generatedLine(d: Pick<Payload, "generated_at" | "sources" | "fixture">, lang: Lang, tz: string): string {
  const at = new Date(d.generated_at);
  const loc = lang === "en" ? "en-US" : "pt-BR";
  let clock = "";
  if (!Number.isNaN(at.getTime())) {
    try {
      clock = new Intl.DateTimeFormat(loc, { timeZone: tz, hour: "2-digit", minute: "2-digit", timeZoneName: "short" }).format(at);
    } catch {
      clock = new Intl.DateTimeFormat(loc, { hour: "2-digit", minute: "2-digit", timeZoneName: "short" }).format(at);
    }
  }
  // the data behind the numbers; the headlines' publishers are not "active sources" (they show in the footer)
  const names = sourceNames(d.sources.filter((s) => s.en !== "Headlines")).join(", ");
  if (lang === "en") return `Data generated at ${clock}${names ? ` from your active sources: ${names}` : ""}.${d.fixture ? " Fictional demo data." : ""}`;
  return `Dados gerados às ${clock}${names ? ` com as fontes ativas: ${names}` : ""}.${d.fixture ? " Dados fictícios de demonstração." : ""}`;
}

/** The language shown: the panel's choice, else the app's. */
export const pickLang = (chosen: Lang | undefined, app: string): Lang => chosen ?? (app === "en" ? "en" : "pt");
