// Table kit, pure part (no DOM, no imports: unit-tested by tests/tablekit.test.ts). The DOM half is tablekit.ts; the
// shared table() helper in ui.ts glues the two. What lives here: the sort comparator and the 3-state sort cycle, the
// text filter, CSV cell formatting, column-order maths for hidden columns, and the table-state / saved-view
// (de)serialisation over the same local prefs the width and order preferences use.

export type SortDir = "asc" | "desc";
export interface SortState { key: string; dir: SortDir }

/** Everything a saved view remembers about one table shape (the column keys joined, ui.ts `osig`). */
export interface TableState {
  /** Column keys the user hid (never all of them). */
  hidden: string[];
  /** Column keys in the user's order; null = the table's own order. */
  order: string[] | null;
  /** Saved widths by column key (negative = cut on purpose, see ui.ts resizableColumns); null = automatic. */
  widths: Record<string, number> | null;
  sort: SortState | null;
  filter: string;
  /** First column sticks to the left edge while the table scrolls sideways. */
  frozen: boolean;
}

export interface SavedView { name: string; at: number; state: TableState }

/** The prefs store: ui.ts passes state.ts load/save, the tests a plain object. */
export interface PrefStore {
  get<T>(key: string, fallback: T): T;
  set(key: string, value: unknown): void;
}

// Pref keys. colorder / colw are the ones table() always had (and sync.ts carries); the others are the kit's.
export const K_ORDER = "pbb.colorder";
export const K_WIDTHS = "pbb.colw";
export const K_HIDDEN = "pbb.colhide";
export const K_FROZEN = "pbb.colfrz";
export const K_VIEWS = "pbb.tkviews";

/** A table with fewer rows than this gets no kit button (a three-row list has nothing to sort or filter). */
export const KIT_MIN_ROWS = 5;
export const MAX_VIEWS = 20;
export const MAX_NAME = 40;

// ---------------------------------------------------------------------------------------------------- sorting

export const isBlank = (v: unknown): boolean =>
  v === null || v === undefined || (typeof v === "number" && Number.isNaN(v)) || (typeof v === "string" && (v.trim() === "" || v.trim() === "—"));

const ISO_DATE = /^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$/;
const PLAIN_NUMBER = /^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$/;

interface Key { rank: 0 | 1 | 2; n: number; s: string }
const collator = typeof Intl !== "undefined" ? new Intl.Collator(undefined, { numeric: true, sensitivity: "base" }) : null;

/** A value as a sort key: numbers before dates before text (a column that mixes kinds still has a total order). */
function sortKey(v: unknown): Key {
  if (typeof v === "number") return { rank: 0, n: v, s: "" };
  if (typeof v === "boolean") return { rank: 0, n: v ? 1 : 0, s: "" };
  if (v instanceof Date) return { rank: 1, n: v.getTime(), s: "" };
  const s = String(v).trim();
  if (PLAIN_NUMBER.test(s)) return { rank: 0, n: Number(s), s };
  if (ISO_DATE.test(s)) {
    const ms = Date.parse(s.length === 10 ? `${s}T00:00:00Z` : s);
    if (!Number.isNaN(ms)) return { rank: 1, n: ms, s };
  }
  return { rank: 2, n: 0, s };
}

/** Ascending order of two non-blank values: numeric for numbers (and numeric strings), chronological for dates (Date
 *  or ISO text), natural case/accent-insensitive order for text ("a2" < "a10"). Blanks are the caller's business. */
export function compareValues(a: unknown, b: unknown): number {
  const x = sortKey(a), y = sortKey(b);
  if (x.rank !== y.rank) return x.rank - y.rank;
  if (x.rank === 2) return collator ? collator.compare(x.s, y.s) : x.s < y.s ? -1 : x.s > y.s ? 1 : 0;
  return x.n < y.n ? -1 : x.n > y.n ? 1 : 0;
}

/** Stable sort of `rows` by `value(row)`. Blank values (null, NaN, "", "—") go last in both directions; ties keep the
 *  original order. `sort` null returns the rows as they came. Never mutates its input. */
export function sortRows<T>(rows: readonly T[], value: (r: T) => unknown, sort: SortState | null): T[] {
  if (!sort) return rows.slice();
  const sign = sort.dir === "asc" ? 1 : -1;
  const dec = rows.map((r, i) => ({ r, i, v: value(r) }));
  dec.sort((p, q) => {
    const pb = isBlank(p.v), qb = isBlank(q.v);
    if (pb || qb) return pb && qb ? p.i - q.i : pb ? 1 : -1;
    return compareValues(p.v, q.v) * sign || p.i - q.i;
  });
  return dec.map((d) => d.r);
}

/** The 3-state click cycle on a header: off -> first direction -> the other -> off. Numeric columns start with the
 *  biggest on top (descending), text columns with A first (ascending); another column starts a fresh cycle. */
export function nextSort(cur: SortState | null, key: string, numeric: boolean): SortState | null {
  const first: SortDir = numeric ? "desc" : "asc";
  if (!cur || cur.key !== key) return { key, dir: first };
  if (cur.dir === first) return { key, dir: first === "asc" ? "desc" : "asc" };
  return null;
}

// ---------------------------------------------------------------------------------------------------- filter

/** Lower case, accents stripped, spaces folded: how both the query and the cells are compared. */
export function normText(s: string): string {
  return s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/\s+/g, " ").trim();
}

/** Every word of the query must occur in some visible cell of the row (AND over words, any cell); empty query = all. */
export function matchesFilter(cells: readonly string[], query: string): boolean {
  const words = normText(query).split(" ").filter(Boolean);
  if (!words.length) return true;
  const hay = cells.map(normText).join("\u0001");
  return words.every((w) => hay.includes(w));
}

// ---------------------------------------------------------------------------------------------------- CSV

const NUMBERISH = /^[+-]?(?:\d+(?:[.,]\d+)*|[.,]\d+)(?:[eE][+-]?\d+)?\s?%?$/;

/** A cell a spreadsheet would run as a formula (text starting with = + - @, tab or CR) gets a leading apostrophe;
 *  a plain signed number or percentage typed as text ("-3,5%") is left alone. Numbers are never touched. */
export function csvSafeCell(v: unknown): unknown {
  if (typeof v !== "string") return v;
  if (!/^[=+\-@\t\r]/.test(v) || NUMBERISH.test(v.trim())) return v;
  return `'${v}`;
}

/** One CSV field: empty for null/undefined, quoted when it holds a comma, semicolon, quote, CR or LF. */
export function csvCell(v: unknown): string {
  const s = v === null || v === undefined ? "" : String(v);
  return /[",;\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

/** The table's CSV text (header + rows, CRLF lines); the file itself goes out through ui.downloadCsv. */
export function csvText(header: readonly string[], rows: readonly (readonly unknown[])[]): string {
  return [header, ...rows].map((r) => r.map(csvCell).join(",")).join("\r\n");
}

/** A file name for an export: the title with the characters Windows refuses replaced, trimmed, capped. */
export function exportName(title: string | null | undefined, fallback: string): string {
  const s = (title ?? "").replace(/[\\/:*?"<>|\u0000-\u001f]+/g, "_").replace(/\s+/g, " ").trim().slice(0, 80);
  return s || fallback;
}

// ---------------------------------------------------------------------------------------------------- columns

/** The saved order (keys) applied to `keys`; keys the saved order doesn't know keep their place at the end, keys it
 *  names but the table no longer has are dropped. Same rule as ui.ts ordered(). */
export function applyOrder(keys: readonly string[], order: readonly string[] | null | undefined): string[] {
  if (!order) return keys.slice();
  const have = new Set(keys);
  const out = order.filter((k, i) => have.has(k) && order.indexOf(k) === i);
  return out.length ? [...out, ...keys.filter((k) => !out.includes(k))] : keys.slice();
}

/** Columns that are not hidden. Never empty: a hidden list that names every column hides nothing. */
export function visibleKeys(keys: readonly string[], hidden: readonly string[]): string[] {
  const out = keys.filter((k) => !hidden.includes(k));
  return out.length ? out : keys.slice();
}

/** Drag-to-move over the visible columns, written back into the full order so hidden columns keep their place:
 *  `full` = every key in the current order, `visible` = the shown ones, move visible[from] to index `to`. */
export function reorderFull(full: readonly string[], visible: readonly string[], from: number, to: number): string[] {
  const vis = visible.slice();
  const [k] = vis.splice(from, 1);
  if (k === undefined) return full.slice();
  vis.splice(to, 0, k);
  const rest = full.filter((x) => x !== k);
  const next = vis[to + 1];
  if (next !== undefined && rest.includes(next)) rest.splice(rest.indexOf(next), 0, k);
  else {
    const prev = vis[to - 1];
    rest.splice(prev === undefined || !rest.includes(prev) ? rest.length : rest.indexOf(prev) + 1, 0, k);
  }
  return rest;
}

// ---------------------------------------------------------------------------------------------------- state and views

export const defaultState = (): TableState => ({ hidden: [], order: null, widths: null, sort: null, filter: "", frozen: false });

const strs = (v: unknown, known?: readonly string[]): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === "string" && (!known || known.includes(x))) : [];

/** Anything stored (or typed into a saved view) as a TableState; `known` = the table's column keys. Bad parts are
 *  dropped, never thrown on: a damaged pref must not stop a table from drawing. */
export function sanitizeState(raw: unknown, known: readonly string[]): TableState {
  const o = (raw && typeof raw === "object" ? raw : {}) as Record<string, any>;
  const hidden = [...new Set(strs(o.hidden, known))];
  const order = Array.isArray(o.order) ? strs(o.order, known) : null;
  let widths: Record<string, number> | null = null;
  if (o.widths && typeof o.widths === "object") {
    const w: Record<string, number> = {};
    for (const [k, v] of Object.entries(o.widths)) if (typeof v === "number" && Number.isFinite(v) && v !== 0 && (k === "#" || known.includes(k))) w[k] = v;
    if (Object.keys(w).length) widths = w;
  }
  const s = o.sort;
  const sort: SortState | null = s && typeof s === "object" && typeof s.key === "string" && known.includes(s.key) && (s.dir === "asc" || s.dir === "desc")
    ? { key: s.key, dir: s.dir } : null;
  return {
    hidden: hidden.length >= known.length ? [] : hidden,
    order: order && order.length ? order : null,
    widths,
    sort,
    filter: typeof o.filter === "string" ? o.filter.slice(0, 200) : "",
    frozen: o.frozen === true,
  };
}

/** The persisted part of a table's state (order, widths, hidden columns, frozen first column); sort and filter are
 *  session-only and come from the caller. */
export function readPrefs(store: PrefStore, sig: string, known: readonly string[]): Pick<TableState, "hidden" | "order" | "widths" | "frozen"> {
  const st = sanitizeState({
    hidden: store.get<Record<string, string[]>>(K_HIDDEN, {})[sig],
    order: store.get<Record<string, string[]>>(K_ORDER, {})[sig],
    widths: store.get<Record<string, Record<string, number>>>(K_WIDTHS, {})[sig],
    frozen: store.get<Record<string, boolean>>(K_FROZEN, {})[sig] === true,
  }, known);
  return { hidden: st.hidden, order: st.order, widths: st.widths, frozen: st.frozen };
}

function setKey<V>(store: PrefStore, key: string, sig: string, value: V | null | undefined) {
  const all = store.get<Record<string, V>>(key, {});
  if (value === null || value === undefined) delete all[sig];
  else all[sig] = value;
  store.set(key, all);
}

/** Write the persisted part back (null / empty = the default, which removes the key). */
export function writePrefs(store: PrefStore, sig: string, p: Partial<Pick<TableState, "hidden" | "order" | "widths" | "frozen">>) {
  if (p.hidden !== undefined) setKey(store, K_HIDDEN, sig, p.hidden.length ? p.hidden : null);
  if (p.order !== undefined) setKey(store, K_ORDER, sig, p.order && p.order.length ? p.order : null);
  if (p.widths !== undefined) setKey(store, K_WIDTHS, sig, p.widths && Object.keys(p.widths).length ? p.widths : null);
  if (p.frozen !== undefined) setKey(store, K_FROZEN, sig, p.frozen ? true : null);
}

/** Saved views of one table shape, damaged entries dropped, newest name wins on duplicates, capped. */
export function parseViews(raw: unknown, known: readonly string[]): SavedView[] {
  if (!Array.isArray(raw)) return [];
  const out: SavedView[] = [];
  for (const v of raw) {
    const name = typeof v?.name === "string" ? v.name.trim().slice(0, MAX_NAME) : "";
    if (!name || out.some((x) => x.name.toLowerCase() === name.toLowerCase())) continue;
    out.push({ name, at: typeof v.at === "number" && Number.isFinite(v.at) ? v.at : 0, state: sanitizeState(v.state, known) });
  }
  return out.slice(0, MAX_VIEWS);
}

export const readViews = (store: PrefStore, sig: string, known: readonly string[]): SavedView[] =>
  parseViews(store.get<Record<string, unknown>>(K_VIEWS, {})[sig], known);

/** Add a view or replace the one with the same name (case-insensitive); an empty name saves nothing. When the list is
 *  full the oldest view makes room. */
export function upsertView(list: readonly SavedView[], name: string, state: TableState, now = Date.now()): SavedView[] {
  const nm = name.trim().replace(/\s+/g, " ").slice(0, MAX_NAME);
  if (!nm) return list.slice();
  const rest = list.filter((v) => v.name.toLowerCase() !== nm.toLowerCase());
  const out = [...rest, { name: nm, at: now, state: JSON.parse(JSON.stringify(state)) as TableState }];
  return out.length > MAX_VIEWS ? out.sort((a, b) => a.at - b.at).slice(out.length - MAX_VIEWS) : out;
}

export const removeView = (list: readonly SavedView[], name: string): SavedView[] =>
  list.filter((v) => v.name.toLowerCase() !== name.toLowerCase());

export function writeViews(store: PrefStore, sig: string, list: readonly SavedView[]) {
  setKey(store, K_VIEWS, sig, list.length ? list : null);
}

/** The state to save as a view: persisted prefs + the session's sort and filter. */
export function snapshot(store: PrefStore, sig: string, known: readonly string[], session: Pick<TableState, "sort" | "filter">): TableState {
  return sanitizeState({ ...readPrefs(store, sig, known), sort: session.sort, filter: session.filter }, known);
}

/** Make a saved view the table's state: prefs are written, the sort and filter are returned for the session. */
export function restoreView(store: PrefStore, sig: string, known: readonly string[], view: SavedView): Pick<TableState, "sort" | "filter"> {
  const st = sanitizeState(view.state, known);
  writePrefs(store, sig, { hidden: st.hidden, order: st.order, widths: st.widths, frozen: st.frozen });
  return { sort: st.sort, filter: st.filter };
}
