// Pure logic of NOTE / UDF (docs/rms.md): title patterns, markdown toolbar edits, the "Insert data" block, mailto,
// field-value helpers. No DOM, no imports: unit-tested in tests/note-core.test.ts.

export const FIELD_RE = /^UD_[A-Z0-9]+(_[A-Z0-9]+)+$/;
export const DEFAULT_NOTE_FIELDS = ["STAGE", "REC", "TARGET_PX", "BULL_TARGET", "BEAR_TARGET", "THESIS", "THEME", "ANALYST", "CONVICTION"];
/** Document types of the worker (rms.DOC_TYPES), for the editor's picker and the reader's label. */
export const DOC_TYPES_FALLBACK: [string, string, string][] = [
  ["note", "Nota", "Note"], ["new_idea", "Nova ideia", "New Idea"], ["thesis", "Nota de tese", "Thesis Note"],
  ["initiation", "Início de cobertura", "Initiation"], ["rec_update", "Atualização de recomendação", "Recommendation Update"],
  ["earnings", "Resultado", "Earnings"], ["event_driven", "Evento", "Event Driven"], ["model", "Modelo da empresa", "Company Model"],
  ["kpi_update", "Atualização de KPIs", "KPI Update"], ["meeting", "Reunião", "Meeting"], ["engagement", "Engajamento ESG", "ESG Engagement"],
  ["risk_review", "Revisão de risco", "Risk Review"], ["post_mortem", "Pós-morte", "Post-mortem"],
  ["price_update", "Atualização de preço", "Price Update"], ["email", "E-mail", "E-mail"], ["other", "Outro", "Other"],
];

/** "Q1 26" for an ISO date (calendar quarter). */
export function quarterOf(iso: string): string {
  const m = /^(\d{4})-(\d{2})/.exec(iso);
  if (!m) return "";
  return `Q${Math.floor((Number(m[2]) - 1) / 3) + 1} ${m[1].slice(2)}`;
}

/** Template title pattern: {name} {ticker} {q} {date}; {NAME} = upper-cased name. */
export function fillTitle(pattern: string, v: { name?: string | null; ticker?: string; date?: string }): string {
  const date = v.date ?? "";
  const name = v.name || v.ticker || "";
  return pattern
    .replace(/\{NAME\}/g, name.toUpperCase())
    .replace(/\{name\}/g, name)
    .replace(/\{ticker\}/g, v.ticker ?? "")
    .replace(/\{TICKER\}/g, (v.ticker ?? "").toUpperCase())
    .replace(/\{q\}/g, quarterOf(date))
    .replace(/\{date\}/g, date)
    .trim();
}

export const parseList = (s: string): string[] => [...new Set(s.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean))];
export const parseTickers = (s: string): string[] => parseList(s.toUpperCase());
export const parseTags = (s: string): string[] => [...new Set(s.split(/[,;]+/).map((x) => x.trim()).filter(Boolean))];

export type Fmt = "bold" | "italic" | "h2" | "h3" | "ul" | "ol" | "table" | "link" | "quote";
export interface Edit { text: string; start: number; end: number }

/** Apply a toolbar action to `text` with the selection [s, e). */
export function applyFormat(text: string, s: number, e: number, fmt: Fmt): Edit {
  const sel = text.slice(s, e);
  const wrap = (a: string, b: string, ph: string): Edit => {
    const inner = sel || ph;
    return { text: text.slice(0, s) + a + inner + b + text.slice(e), start: s + a.length, end: s + a.length + inner.length };
  };
  // line formats act on whole lines covered by the selection
  const lines = (prefix: (i: number) => string, ph: string): Edit => {
    const ls = text.lastIndexOf("\n", s - 1) + 1;
    let le = text.indexOf("\n", e);
    if (le < 0) le = text.length;
    const block = text.slice(ls, le) || ph;
    const out = block.split("\n").map((l, i) => prefix(i) + l).join("\n");
    return { text: text.slice(0, ls) + out + text.slice(le), start: ls, end: ls + out.length };
  };
  switch (fmt) {
    case "bold": return wrap("**", "**", "bold");
    case "italic": return wrap("*", "*", "italic");
    case "h2": return lines(() => "## ", "Heading");
    case "h3": return lines(() => "### ", "Heading");
    case "ul": return lines(() => "- ", "item");
    case "ol": return lines((i) => `${i + 1}. `, "item");
    case "quote": return lines(() => "> ", "quote");
    case "link": {
      const label = sel || "text";
      const ins = `[${label}](https://)`;
      const st = s + label.length + 3;
      return { text: text.slice(0, s) + ins + text.slice(e), start: st, end: st + 8 };
    }
    case "table": {
      const ins = "\n| Col A | Col B | Col C |\n|---|---|---|\n|  |  |  |\n|  |  |  |\n";
      return { text: text.slice(0, e) + ins + text.slice(e), start: e + ins.length, end: e + ins.length };
    }
  }
}

export function insertAt(text: string, pos: number, ins: string): Edit {
  const pre = pos > 0 && text[pos - 1] !== "\n" ? "\n\n" : "";
  const post = text[pos] !== undefined && text[pos] !== "\n" ? "\n\n" : "\n";
  const all = pre + ins + post;
  return { text: text.slice(0, pos) + all + text.slice(pos), start: pos + all.length, end: pos + all.length };
}

const n2 = (v: unknown, d = 2): string => (typeof v === "number" && isFinite(v) ? v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—");
const p2 = (v: unknown): string => (typeof v === "number" && isFinite(v) ? `${v > 0 ? "+" : ""}${(Math.abs(v) < 1.5 ? v * 100 : v).toFixed(1)}%` : "—");
const big = (v: unknown): string => {
  if (typeof v !== "number" || !isFinite(v)) return "—";
  const a = Math.abs(v);
  return a >= 1e12 ? `${(v / 1e12).toFixed(2)}T` : a >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : a >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : n2(v, 0);
};

/** Markdown table "Data as of <date>" built from GET /api/rms/snapshot/<ticker>. */
export function snapshotMarkdown(s: any, fieldLabels: Record<string, string> = {}): string {
  const asof = s?.price_date ?? s?.asof ?? "";
  const cur = s?.currency ? ` ${s.currency}` : "";
  const rows: [string, string][] = [
    ["Price", `${n2(s?.price)}${s?.price == null ? "" : cur}`],
    ["Chg 1d", p2(s?.chg_1d)], ["Chg YTD", p2(s?.chg_ytd)], ["Mkt cap", big(s?.mcap)],
    ["P/E", n2(s?.pe, 1)], ["EV/EBITDA", n2(s?.ev_ebitda, 1)], ["Div yield", p2(s?.div_yield)],
    ["Consensus target", n2(s?.consensus_target)], ["# analysts", s?.n_analysts == null ? "—" : String(s.n_analysts)],
  ];
  for (const [k, v] of Object.entries(s?.fields ?? {})) {
    const val = v && typeof v === "object" && "value" in (v as any) ? (v as any).value : v;
    if (val == null || val === "") continue;
    rows.push([fieldLabels[k] ?? k, String(val).replace(/\|/g, "/").replace(/\s*\n\s*/g, " ")]);
  }
  const head = `**${s?.ticker ?? ""}${s?.name ? ` - ${s.name}` : ""}** - Data as of ${asof}`;
  return `${head}\n\n| Metric | Value |\n|---|---|\n${rows.map(([a, b]) => `| ${a} | ${b} |`).join("\n")}`;
}

/** Markdown reduced to plain text (mail body). */
export function plainText(md: string): string {
  return md.replace(/\r/g, "").replace(/^\s*\|?[\s:|-]+\|[\s:|-]*$/gm, "")
    .replace(/^#{1,6}\s+/gm, "").replace(/\*\*(.+?)\*\*/g, "$1").replace(/\*(.+?)\*/g, "$1").replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$1 ($2)").replace(/^\s*\|/gm, "").replace(/\|\s*$/gm, "").replace(/\s*\|\s*/g, "  ")
    .replace(/\n{3,}/g, "\n\n").trim();
}

export function mailtoUrl(title: string, body: string, cap = 1500): string {
  let text = plainText(body);
  if (text.length > cap) text = text.slice(0, cap).trimEnd() + "…";
  return `mailto:?subject=${encodeURIComponent(title)}&body=${encodeURIComponent(text)}`;
}

/** Stage / option colour token: "--stage-<value>" for the stage field, else the option's own token. */
export function optionColor(field: string, opt: { value: string; color?: string | null }): string | null {
  if (opt.color) return /^--/.test(opt.color) ? `var(${opt.color})` : opt.color;
  if (/_STAGE$/.test(field)) return `var(--stage-${opt.value.toLowerCase()})`;
  return null;
}

export const isNumericKind = (k: string) => ["number", "price", "percent", "int", "integer", "float"].includes(k);

/** Value as shown/edited in a text input. */
export function valueText(v: unknown): string {
  if (v == null) return "";
  if (Array.isArray(v)) return v.join(", ");
  return String(v);
}

/** Value to send for the text typed in an input of `kind` (null = empty / clear). */
export function parseValue(kind: string, s: string): unknown {
  const x = s.trim();
  if (x === "") return null;
  if (isNumericKind(kind)) { const n = Number(x.replace(",", ".")); return isFinite(n) ? n : x; }
  if (kind === "tickers") return parseTickers(x);
  return x;
}

export const sameValue = (a: unknown, b: unknown): boolean => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

export function conflictMessage(msg: string): boolean { return /conflit|conflict/i.test(msg); }

/** Only fields the user changed: {FIELD: value} (values to clear are null). */
export function changedValues(orig: Record<string, unknown>, now: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(now)) if (!sameValue(orig[k] ?? null, v ?? null)) out[k] = v ?? null;
  return out;
}
