// Lists of securities that travel by drag and drop between the terminal and PBQuant Desktop (docs/pbquant-lists.md).
// The parts with no DOM and no imports: the payload, its encoding on a DataTransfer and the reading of plain text.
//
// One drag carries the same list three ways, so every target can read it:
//   text/pbb-list    the payload below as JSON (terminal panels, PBQuant list fields, the notebook)
//   text/pbb-ticker  the first id, when the list has exactly one (the drop of a single security, panels.ts)
//   text/plain       one id per line (any text field, Excel, another program)
// The same strings are read by pbq/theme/labextension/static/pbqwidgets.js inside JupyterLab and published apps.

export const PBB_LIST = "text/pbb-list";
export const PBB_TICKER = "text/pbb-ticker";

/** What a list holds. `mixed` when the screen does not know (a pasted list). */
export type ListKind = "equity" | "bond" | "fund" | "series" | "index" | "mixed";

export interface ListItem {
  /** The id the worker and `pql` read: PETR4, AAPL.US, a debenture code (PETR16), an ISIN, a Tesouro symbol, SGS:432… */
  id: string;
  name?: string;
  /** Asset class of this item when the list is mixed. */
  kind?: ListKind;
}

export interface PbbList {
  v: 1;
  kind: ListKind;
  /** The function the list came from (EQS, W, MEMB, DEB, SRCH, COMB, PORT, PBQuant…). */
  source: string;
  /** What the user would call it: "EQS roe > 15%", "W @DIVIDENDOS", "Membros IBOV". */
  title: string;
  items: ListItem[];
  /** ISO time the drag started. */
  at: string;
}

/** Ids are letters, digits and the punctuation that ids carry (. - : ^ _ / =); at most 64 characters. */
const ID_RE = /^[A-Za-z0-9^][A-Za-z0-9.\-:^_/=]{0,63}$/;
export const MAX_ITEMS = 2000;

export const cleanId = (s: string): string | null => {
  const id = s.trim().replace(/^["'`]+|["'`,;]+$/g, "");
  return ID_RE.test(id) ? id : null;
};

/** A list from a screen: trims, drops empty and repeated ids (first one wins), caps the size. */
export function makeList(source: string, title: string, items: (ListItem | string)[], kind: ListKind = "equity", now = new Date()): PbbList {
  const seen = new Set<string>();
  const out: ListItem[] = [];
  for (const raw of items) {
    const it = typeof raw === "string" ? { id: raw } : raw;
    const id = cleanId(it.id ?? "");
    if (!id || seen.has(id.toUpperCase())) continue;
    seen.add(id.toUpperCase());
    out.push({ id, ...(it.name ? { name: String(it.name).slice(0, 120) } : {}), ...(it.kind ? { kind: it.kind } : {}) });
    if (out.length >= MAX_ITEMS) break;
  }
  return { v: 1, kind, source: source.slice(0, 24), title: title.slice(0, 120), items: out, at: now.toISOString() };
}

/** Ids of free text: one per line, or separated by commas, semicolons, tabs or spaces. A line "PETR4\tPetrobras" (a
 *  table copied from Excel) keeps its first cell. Words that cannot be ids are skipped and returned in `rejected`. */
export function parseIdText(text: string): { ids: string[]; rejected: string[] } {
  const ids: string[] = [], rejected: string[] = [];
  const seen = new Set<string>();
  const lines = text.split(/\r?\n/);
  const tabular = lines.filter((l) => l.includes("\t")).length >= Math.max(2, lines.length / 2);
  for (const line of lines) {
    const parts = tabular ? [line.split("\t")[0]] : line.split(/[,;\t ]+/);
    for (const p of parts) {
      if (!p.trim()) continue;
      const id = cleanId(p);
      if (!id) { if (rejected.length < 50) rejected.push(p.trim().slice(0, 40)); continue; }
      if (seen.has(id.toUpperCase())) continue;
      seen.add(id.toUpperCase());
      ids.push(id);
      if (ids.length >= MAX_ITEMS) return { ids, rejected };
    }
  }
  return { ids, rejected };
}

const KINDS: ListKind[] = ["equity", "bond", "fund", "series", "index", "mixed"];

/** A payload read back from JSON (another window, PBQuant): anything that does not fit the shape gives null. */
export function decodeList(json: string): PbbList | null {
  let d: any;
  try { d = JSON.parse(json); } catch { return null; }
  if (!d || typeof d !== "object" || d.v !== 1 || !Array.isArray(d.items)) return null;
  const kind = KINDS.includes(d.kind) ? d.kind as ListKind : "mixed";
  const items = d.items.map((x: any) => (typeof x === "string" ? { id: x }
    : x && typeof x === "object" ? { id: String(x.id ?? ""), name: typeof x.name === "string" ? x.name : undefined,
                                    kind: KINDS.includes(x.kind) ? x.kind : undefined } : { id: "" }));
  const list = makeList(typeof d.source === "string" ? d.source : "?", typeof d.title === "string" ? d.title : "", items, kind);
  if (typeof d.at === "string" && !Number.isNaN(Date.parse(d.at))) list.at = d.at;
  return list.items.length ? list : null;
}

/** What a DataTransfer gets for a list (setData(type, value) for each pair). */
export function encodeList(list: PbbList): [string, string][] {
  const out: [string, string][] = [[PBB_LIST, JSON.stringify(list)], ["text/plain", list.items.map((x) => x.id).join("\n")]];
  if (list.items.length === 1) out.push([PBB_TICKER, list.items[0].id]);
  return out;
}

/** Read a list from what a drop offers: our payload first, then a single security, then plain text (when `plain`). */
export function readList(types: readonly string[], get: (type: string) => string, plain = true): PbbList | null {
  if (types.includes(PBB_LIST)) {
    const l = decodeList(get(PBB_LIST));
    if (l) return l;
  }
  if (types.includes(PBB_TICKER)) {
    const id = get(PBB_TICKER);
    if (cleanId(id)) return makeList("?", id, [id], "mixed");
  }
  if (plain && types.includes("text/plain")) {
    const { ids } = parseIdText(get("text/plain"));
    if (ids.length) return makeList("?", "", ids, "mixed");
  }
  return null;
}

/** True when a drag may hold a list (dragover cannot read the data, only the types). */
export const mayHoldList = (types: readonly string[]) => types.includes(PBB_LIST);

/** One-line description for a menu head or a toast: "EQS · 12 ativos". */
export function listCaption(list: PbbList, lang: "pt" | "en" = "pt"): string {
  const n = list.items.length;
  const what = lang === "pt"
    ? ({ equity: n === 1 ? "ativo" : "ativos", bond: n === 1 ? "título" : "títulos", fund: n === 1 ? "fundo" : "fundos",
         series: n === 1 ? "série" : "séries", index: n === 1 ? "índice" : "índices", mixed: n === 1 ? "item" : "itens" })[list.kind]
    : ({ equity: n === 1 ? "security" : "securities", bond: n === 1 ? "bond" : "bonds", fund: n === 1 ? "fund" : "funds",
         series: "series", index: n === 1 ? "index" : "indices", mixed: n === 1 ? "item" : "items" })[list.kind];
  const head = list.title || list.source;
  return `${head && head !== "?" ? `${head} · ` : ""}${n} ${what}`;
}

/** The list as a Python literal for a notebook cell. */
export function pythonLiteral(list: PbbList, name = "lista"): string {
  const ids = list.items.map((x) => JSON.stringify(x.id));
  const body = ids.length <= 8 ? ids.join(", ") : `\n    ${ids.reduce<string[]>((rows, id, i) => {
    if (i % 8 === 0) rows.push(id); else rows[rows.length - 1] += `, ${id}`;
    return rows;
  }, []).join(",\n    ")},\n`;
  const note = `${list.source !== "?" ? list.source : ""}${list.title && list.title !== list.source ? ` · ${list.title}` : ""}`.trim();
  return `${name} = [${body}]${note ? `  # ${note.replace(/\s+/g, " ")}` : ""}`;
}
