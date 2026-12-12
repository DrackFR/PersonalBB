import type { MenuItem } from "./menus";
import type { ViewRefresh } from "./refresh";

export interface Ctx {
  fn: string;
  security?: string;
  tails: string[];
}

export type Badge = "fresh" | "stale" | "fixture" | "manual" | "error";

/** Panel status line: fonte · evento · publicado · ingerido · base · badge */
export interface StatusInfo {
  source?: string;
  event?: string | null;
  published?: string | null;
  ingested?: string | null;
  base?: string;
  badge?: Badge;
  badgeText?: string;
}

export interface ExportData {
  name: string;
  header: string[];
  rows: (string | number | null | undefined)[][];
}

export interface View {
  panelId: number;
  ctx: Ctx;
  body: HTMLElement;
  tool: HTMLElement;
  signal: AbortSignal;
  status(s: StatusInfo): void;
  subtitle(s: string): void;
  /** Run a command line as if typed into this panel. */
  run(cmd: string): void;
  /** Re-render this panel with new tails (same function/security). */
  retail(tails: string[]): void;
  /** Run this panel's current function again (the Retry button of an error). */
  reload?(): void;
  /** Load a security into the other panels of this panel's link group (monitor click). */
  link(security: string): void;
  /** This panel's link group now (A–F), or null when ungrouped, pinned or detached. Read lazily: the group can change
   *  without the function re-rendering (linked charts, functions/chartlink.ts). Panels only. */
  linkGroup?(): string | null;
  /** The table Excel / CSV / SNAP export; `manifests`: the C12 execution manifest(s) of the answer(s) that table
   *  comes from (body.manifest), sent with a SNAP snapshot (docs/manifests.md). */
  setExport(fn: () => ExportData, opts?: { manifests?: unknown[] }): void;
  /** The list of securities the screen shows (EQS results, a W list, index members, bonds found…): the panel's title
   *  line gets the list handle, which drags the whole list onto another panel or into PBQuant (listdrag.ts). Read when
   *  the drag starts; return null while there is nothing to drag. Panels only. */
  setList?(fn: () => import("./listdrag-core").PbbList | null): void;
  /** Downloads the table set with setExport as CSV (the panel menu's Export CSV), for an in-screen button. */
  exportCsv?(): void;
  onDispose(fn: () => void): void;
  /** Schedule a refresh while this view is visible. The returned function stops it early. */
  every: ViewRefresh;
  /** Menu row above the panel's tab strip ("Criar feed | Opções ▾ | Abrir busca"); hidden while empty. Panels only. */
  menu?: HTMLElement;
  /** Slot of the shared security header (shell/sechead.ts securityHeader mounts its strip here, above the function's
   *  toolbar; the panel hides the title-line quote and the footer's freshness text while it is mounted). Panels only. */
  header?: HTMLElement;
  /** A gear on this panel's active tab that runs `fn` (the feed settings of NEWS); cleared when the panel moves on. */
  tabGear?(fn: (anchor: HTMLElement) => void, title: string): void;
  /** Open `ctx` in a new tab of this panel, optionally named. */
  newTab?(ctx: Ctx, name?: string): void;
  /** Rename this panel's active tab ("" = back to the function's name). */
  renameTab?(name?: string): void;
  /** The function's own entries for the right-click menu of its tab and of the panel header (W: new list, new group…);
   *  without it the menu offers the toolbar's buttons. */
  tabMenu?(items: () => MenuItem[]): void;
}

export interface FnDef {
  name: string;
  title: [pt: string, en: string];
  needsSecurity?: boolean;
  /** Example commands for the "no security loaded" state (default: PETR4/DEMO3 + name). */
  examples?: string[];
  /** Recognised tail tokens, so "CHART PETR4 5Y" can tell security from tail. */
  tails?: string[];
  usage: string;
  /** For a function whose module has not loaded yet, only the first sentence until loadHelp() (command.ts) resolves. */
  help: [pt: string, en: string];
  /** Muscle-memory aliases, active only with ":alias on". */
  aliases?: string[];
  /** Opens in a tab of its own: a panel showing another function keeps it and gains a tab (add-ons such as KRNS AI). */
  ownTab?: boolean;
  /** Bare panel (FQ): the title bar overlays the content and fades in only under the pointer; no quote strip, menu row,
   *  tool row or status line, so the function's body fills the whole panel. */
  bare?: boolean;
  /** Optional Python packs (worker packs.py: "schema", "analysis", "plots") the function needs. While one is not
   *  installed the panel shows the install card instead of calling render (packs.ts). */
  needs?: string[];
  render(v: View): Promise<void> | void;
}
