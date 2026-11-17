// Table kit, DOM half (logic: tablekit-core.ts, look: tablekit.css, glue: ui.ts table()). Every grid built by the shared
// table() helper with KIT_MIN_ROWS or more rows gets one compact "⋮" button in its last header cell. It opens a small
// panel: row filter, sort state, freeze first column, CSV export of what is on screen, the column chooser (show / hide)
// and the Views section (save, apply and delete named snapshots of columns, order, widths, sort, filter and frozen
// column). Column hiding, frozen column and saved views are per-table-shape local prefs (the same key as the width and
// order prefs: the column keys joined); sort and filter live only for the session, and a few minutes at most: they
// survive the periodic re-render of a live table but not a closed panel.
// Opt out with table(rows, cols, { kit: false }) for a table with behaviour of its own; helpers that decorate a table
// after it is built (portfolio.ts groupHead / expandable / findable) call (tbl as any).kitOff().
import "./tablekit.css";
import { t } from "./format";
import { load, save } from "./state";
import type { ExportData } from "./types";
import type { Col } from "./ui"; // type only: ui.ts imports this module, and the panel (tablekit-panel.ts) imports ui.ts
import { KIT_MIN_ROWS, csvSafeCell, exportName, readPrefs } from "./tablekit-core";
import type { PrefStore, SortState } from "./tablekit-core";

export { KIT_MIN_ROWS } from "./tablekit-core";

/** The shared prefs: state.ts load / save (localStorage, synced with the account for the width and order keys). */
export const store: PrefStore = { get: load, set: save };

export interface KitOpts {
  /** File name of the CSV export (default: the panel's function and security). */
  name?: string;
  /** Fewer rows than this and the table has no kit button (default KIT_MIN_ROWS = 5). */
  minRows?: number;
}

export const kitEnabled = (rows: number, kit: false | KitOpts | undefined): boolean =>
  kit !== false && rows >= (kit?.minRows ?? KIT_MIN_ROWS);

// ---------------------------------------------------------------------------------------------------- session

export interface Session { sort: SortState | null; filter: string; at: number }
const SESSION_TTL = 3 * 60_000;
const sessions = new Map<string, Session>();

/** Sort and filter of one table shape, shared by every rebuild of it (a live panel re-renders every few seconds). */
export function kitSession(sig: string): Session {
  const now = Date.now();
  let s = sessions.get(sig);
  if (!s || now - s.at > SESSION_TTL) {
    s = { sort: null, filter: "", at: now };
    sessions.set(sig, s);
    if (sessions.size > 300) sessions.delete(sessions.keys().next().value as string);
  }
  s.at = now;
  return s;
}

export interface KitStart { hidden: string[]; frozen: boolean; s: Session }
export function kitStart(sig: string, keys: string[]): KitStart {
  const p = readPrefs(store, sig, keys);
  return { hidden: p.hidden, frozen: p.frozen, s: kitSession(sig) };
}

// ---------------------------------------------------------------------------------------------------- text and export

export function textOf(c: unknown): string {
  if (c === null || c === undefined || c === false) return "";
  if (c instanceof Node) return (c.textContent ?? "").replace(/\s+/g, " ").trim();
  return String(c);
}

/** What the filter searches: the cell as the user sees it. */
export const cellText = <T extends Record<string, any>>(c: Col<T>, r: T): string => textOf(c.fmt ? c.fmt(r[c.key], r) : r[c.key]);

/** One CSV value: the column's raw value (numbers stay numbers) or, without one, what the cell shows. */
export function exportCell<T extends Record<string, any>>(c: Col<T>, r: T): unknown {
  const v = c.raw ? c.raw(r) : r[c.key];
  if (v !== null && v !== undefined && typeof v !== "object") return csvSafeCell(v === "—" ? "" : v);
  const s = textOf(c.fmt ? c.fmt(r[c.key], r) : v);
  return csvSafeCell(s === "—" ? "" : s);
}

/** The visible columns and rows, in the order on screen, ready for ui.downloadCsv. */
export function kitExport<T extends Record<string, any>>(name: string, cols: Col<T>[], rows: T[]): ExportData {
  return { name, header: cols.map((c) => c.label || c.key), rows: rows.map((r) => cols.map((c) => exportCell(c, r) as string | number | null)) };
}

/** Default export name: the panel's function and security ("W", "PETR4 FIN") or "tabela". */
export function kitTitle(tbl: HTMLElement, kit: false | KitOpts | undefined): string {
  const fixed = kit ? kit.name : undefined;
  const bar = tbl.closest(".panel")?.querySelector(".ptitle");
  const parts = bar ? [".fn", ".secsel"].map((s) => bar.querySelector(s)?.textContent?.trim() ?? "").filter(Boolean) : [];
  return exportName(fixed ?? parts.join(" "), t("tabela", "table"));
}

// ---------------------------------------------------------------------------------------------------- the button and its panel

/** What the kit asks of the table that owns it (ui.ts table() fills it in). */
export interface KitHost {
  sig: string;
  /** Every column key in the table's own order (hidden ones included) and the header labels by key. */
  keys: string[];
  labels: Record<string, string>;
  tbl: HTMLTableElement;
  /** Header cell that carries the button (the last visible column's). */
  th: HTMLElement;
  session: Session;
  total: number;
  shown: () => number;
  canSort: boolean;
  setFilter: (q: string) => void;
  setSort: (s: SortState | null) => void;
  setFrozen: (on: boolean) => void;
  /** Column prefs changed: rebuild the table and reopen the panel on the new one. */
  relayout: () => void;
  exportCsv: () => void;
}

export interface KitHandle { open: (focusFilter?: boolean) => void; update: () => void; destroy: () => void }

export const hosts = new Map<string, KitHost>();
/** State of the open panel, written by tablekit-panel.ts (a lazy chunk) and read here: `pop` is the open popover,
 *  `keepScroll` the column list's scroll to restore when the table re-lays out and the panel reopens. */
export const kit: { pop: { root: HTMLElement; anchor: HTMLElement; off: () => void } | null; keepScroll: { sig: string; top: number } | null } = { pop: null, keepScroll: null };

export function closeKitPanel() {
  const pop = kit.pop;
  if (!pop) return;
  pop.off();
  pop.root.remove();
  pop.anchor.classList.remove("open");
  kit.pop = null;
}

/** Opens the panel; its code loads on first use (a press on the button preloads it, see attachKit). */
const openPanel = (host: KitHost, anchor: HTMLElement, focusFilter: boolean): void => {
  void import("./tablekit-panel").then((m) => m.openPanel(host, anchor, focusFilter));
};

export function attachKit(h: KitHost): KitHandle {
  hosts.set(h.sig, h);
  installFind();
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "tk-btn";
  btn.setAttribute("aria-haspopup", "dialog");
  btn.title = t("Tabela: filtro, colunas, vistas, exportar (Ctrl+F)", "Table: filter, columns, views, export (Ctrl+F)");
  btn.setAttribute("aria-label", t("Opções da tabela", "Table options"));
  btn.textContent = "⋮";
  btn.addEventListener("pointerenter", () => void import("./tablekit-panel").catch(() => {}), { once: true });
  // a press on the button is neither a sort click nor the start of a column drag
  btn.addEventListener("pointerdown", (e) => e.stopPropagation());
  btn.addEventListener("click", (e) => { e.stopPropagation(); if (kit.pop?.anchor === btn) closeKitPanel(); else openPanel(h, btn, false); });
  h.th.classList.add("tk-hasbtn");
  h.th.append(btn);
  const update = () => {
    const p = readPrefs(store, h.sig, h.keys);
    const filtering = h.session.filter.trim() !== "";
    btn.classList.toggle("on", filtering || p.hidden.length > 0 || p.frozen);
    btn.classList.toggle("cnt", filtering);
    btn.textContent = filtering ? `${h.shown()}/${h.total}` : "⋮";
  };
  update();
  return {
    open: (focusFilter = false) => openPanel(h, btn, focusFilter),
    update,
    destroy: () => { btn.remove(); h.th.classList.remove("tk-hasbtn"); if (kit.pop?.anchor === btn) closeKitPanel(); if (hosts.get(h.sig) === h) hosts.delete(h.sig); },
  };
}

// ---------------------------------------------------------------------------------------------------- Ctrl+F

let findInstalled = false;
/** Ctrl+F over a kit table (the one under the pointer, else the active panel's first) opens its panel on the filter.
 *  Typing fields keep their own Ctrl+F. */
function installFind() {
  if (findInstalled) return;
  findInstalled = true;
  document.addEventListener("keydown", (e) => {
    if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== "f") return;
    if ((e.target as HTMLElement | null)?.closest?.("input, textarea, select, [contenteditable]")) return;
    const tbl = document.querySelector<HTMLTableElement>("table.tk-on:hover") ?? document.querySelector<HTMLTableElement>(".panel.active table.tk-on");
    const open = (tbl as any)?.tkOpen as ((focus?: boolean) => void) | undefined;
    if (!open) return;
    e.preventDefault();
    open(true);
  });
}
