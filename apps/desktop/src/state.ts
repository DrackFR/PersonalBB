// Small persisted settings + command history. localStorage is a per-viewer
// convenience only; every access is guarded so the app works without it.
import { adoptInto, mergeSettings } from "./settings-core";

/** Text roles that can each get their own font (FONTS; see fonts.ts and "font roles" in styles.css). */
export type FontRole = "body" | "head" | "num" | "cmd" | "fixed" | "prose";
/** One role's choice: the theme default (inherits), an installed font by name, or an uploaded file (name = file name). */
export interface RoleFont {
  source: "default" | "file" | "system";
  name: string;
}

export interface Settings {
  lang: "pt" | "en";
  tz: string;
  aliases: boolean;
  /** Last arrangement preset of the panel windows ("1" = only the active panel, a view mode). */
  layout: "2x2" | "1p2" | "3x1" | "1" | "auto";
  /** Window snapping (like Windows' Snap): windows dragged to a side or corner snap there and the snapped ones
   *  re-arrange together. Off = free windows only. */
  snap: boolean;
  /** Two themes (2026-12-12): "dark" = Moderno (default), "classic" = Clássico (design/classic/*.css). "light" is only
   *  what the exports force for a moment (design/theme.ts); a saved "light" becomes "dark". */
  theme: "dark" | "classic" | "light";
  /** Panel tab strip: grey (default) or black (:tabs grey|black, Options → Settings). */
  tabStrip?: "grey" | "black";
  /** Shell generation the settings were last migrated to (2 = modern shell: top bar, workspaces, "modern" theme). */
  shell?: number;
  /** Per-role fonts; a missing role (or source "default") inherits: body from the theme, the others from body. */
  fonts: Partial<Record<FontRole, RoleFont>>;
  /** Appearance (Settings → Geral, appearance.ts): how much chrome widgets draw. "current" keeps the dividers, "quiet"
   *  drops the decorative rules, "sheet" also drops table gridlines and blends headers into the panel. */
  widgetStyle?: "current" | "quiet" | "sheet";
  /** Fill of the selected tab inside widgets (tabs only; not buttons, chips or the workspace tabs). */
  tabColor?: string;
  /** Shape of the tabs inside widgets (panel tabs, page tabs, tab strips; buttons and chips keep theirs). */
  tabShape?: "folder" | "rounded" | "cut" | "square" | "pill" | "underline";
  /** 1 once the tabs' old defaults were replaced (below). */
  tabsLook?: number;
  /** Corners of panels, cards, buttons, fields and menus: "square" (default) has no rounding (appearance.ts). */
  corners?: "rounded" | "square";
  /** Marks the one-time move to the Sentinel look (rounded corners). */
  look?: string;
  /** Active colour theme id ("default" = the plain dark/light tokens; built-ins and custom copies in appearance.ts). */
  colorTheme?: string;
  /** The user's own colour themes (copies of a built-in with edited colours). */
  customThemes?: { id: string; name: string; base: "dark" | "light"; colors: Record<string, string> }[];
  /** Workspace: double-click a widget title bar to fill the workspace (default on). */
  dblFull?: boolean;
  /** Workspace the app opens on at startup: "home" (default; the HOME workspace, first tab) or "last" (the one that was
   *  open when the app closed). Settings → Workspace (appearance.ts workspaceRows); applied in main.ts. */
  startOn?: "home" | "last";
  /** Workspace: free windows move and resize in steps of gridSize px. */
  gridSnap?: boolean;
  gridSize?: number;
  /** Overall font size in percent (Settings → Geral; 100 = the design's sizes). Scales the --fs-* tokens. */
  fontScale?: number;
  /** Reading surfaces (news headlines, company descriptions, ASK answers) in a proportional face: undefined = on, false =
   *  the fixed (monospaced) face. Which face: the "prose" role of fonts (appearance.ts, fonts.ts). */
  proseFont?: boolean;
  /** Row height of tables and lists: "compact" | "comfortable"; unset = the standard look (appearance.ts, --row-h). */
  density?: "compact" | "comfortable";
  /** Brief green/red cell flash when a price ticks (ui.ts flashTick, td.flash-up/down): undefined = on, false = none. */
  tickFlash?: boolean;
  /** Function keys F2–F12: "app" (default: F2 is the search, F9 Govt, F12 Cmdty) or "bloomberg", the terminal's yellow keys (F2 Govt,
   *  F3 Corp, F5 M-Mkt, F8 Equity, F9 Cmdty, F10 Index, F11 Curncy, F12 Port). */
  yellowKeys?: "app" | "bloomberg";
  /** Favourite commands as buttons in the command row: undefined = on, false = hidden (they stay in Options). */
  favBar?: boolean;
  /** Legacy single font (before per-role fonts); read once by the migration below, no longer written. */
  fontSource?: "default" | "file" | "system";
  fontName?: string;
}

const DEFAULTS: Partial<Settings> = { lang: "pt", tz: "America/Sao_Paulo", aliases: false, layout: "2x2", snap: false, theme: "dark", corners: "rounded" };

export const settings: Settings = { ...DEFAULTS, ...load("pbb.settings", {}) } as Settings;

// Fonts: the single font of earlier versions (fontSource/fontName; file in IndexedDB key "user") becomes the
// default-text role. The fixed role inherits default text, so it keeps prefixing the fixed stack as --font-user did.
if (!settings.fonts || typeof settings.fonts !== "object") {
  settings.fonts = {};
  const src = settings.fontSource, name = (settings.fontName ?? "").trim();
  if (src === "file" || (src === "system" && name)) settings.fonts.body = { source: src, name };
  delete settings.fontSource;
  delete settings.fontName;
}

// Themes: "dark" (Moderno) and "classic" (Clássico) since 2026-12-12; anything else, the retired "light" included,
// becomes "dark". (The pre-2026-11-11 names — classic, terminal, navy… — were turned into "dark" back then.)
if (settings.theme !== "dark" && settings.theme !== "classic") {
  settings.theme = "dark";
  save("pbb.settings", settings);
}
// Workspaces saved before the modern shell (2026-10-31) are marked legacy once (pbb.wsLegacy): views were saved only
// on "Save View" then, so the first automatic store on a workspace switch must not overwrite the saved entry (see
// storeCurrent in main.ts).
if (settings.shell !== 2) {
  save("pbb.wsLegacy", true);
  settings.shell = 2;
  save("pbb.settings", settings);
}
// Tabs are the terminal's folder tabs since 2026-11-25: once, the old default (blue, following the corners) and the cut
// corner that stood in for the slant give way to it; a choice made afterwards stays.
if (settings.tabsLook !== 1) {
  if (settings.tabShape === "cut" || settings.tabShape === "rounded") delete settings.tabShape;
  if (settings.tabColor === "blue") delete settings.tabColor;
  settings.tabsLook = 1;
  save("pbb.settings", settings);
}
// The Sentinel look (2026-12-12) rounds the corners by default: once, the old default ("square", saved along with every
// other setting) gives way to it; a choice made afterwards stays.
if (settings.look !== "sentinel") {
  settings.corners = "rounded";
  settings.look = "sentinel";
  save("pbb.settings", settings);
}
// Development only: ?theme=dark|classic opens in that theme without saving it (headless screenshots of each theme).
if (import.meta.env?.DEV) {  // ?. : undefined outside Vite (node unit tests)
  const q = new URLSearchParams(location.search).get("theme");
  if (q === "dark" || q === "classic") settings.theme = q;
}

export const history: string[] = load("pbb.history", []);

export function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage unavailable: keep in memory only */
  }
}

/** The settings as this window last stored or read them (saveSettings writes only what changed since). */
let stored: Record<string, unknown> = structuredClone(settings) as unknown as Record<string, unknown>;
/** A popped-out panel or a Launchpad component has no desk: it never writes the arrangement of the main window's. */
const ownWindow = (() => { try { return new URLSearchParams(location.search).has("solo"); } catch { return false; } })();
const NOT_HERE = ownWindow ? ["layout"] : [];

const rec = settings as unknown as Record<string, unknown>;

export function saveSettings() {
  const now = mergeSettings(load<Record<string, unknown>>("pbb.settings", {}), rec, stored, NOT_HERE);
  save("pbb.settings", now);
  adoptInto(rec, { ...DEFAULTS, fonts: {}, ...now }, stored, NOT_HERE); // what other windows stored meanwhile
  stored = structuredClone(rec);
}

/** Another window stored its settings (a `storage` event's newValue): take them. Returns the keys that changed here. */
export function adoptSettings(newValue: string | null): string[] {
  let next: unknown;
  try { next = JSON.parse(newValue ?? "null"); } catch { return []; }
  if (!next || typeof next !== "object" || Array.isArray(next)) return [];
  const all: Record<string, unknown> = { ...DEFAULTS, fonts: {}, ...(next as Record<string, unknown>) };
  const keys = adoptInto(rec, all, stored, NOT_HERE);
  for (const k of new Set([...Object.keys(all), ...keys])) {
    if (JSON.stringify(rec[k]) !== JSON.stringify(all[k])) continue; // a change of this window's, still to be stored
    if (rec[k] === undefined) delete stored[k];
    else stored[k] = structuredClone(rec[k]);
  }
  return keys;
}

export function pushHistory(cmd: string) {
  const i = history.indexOf(cmd);
  if (i >= 0) history.splice(i, 1);
  history.unshift(cmd);
  history.length = Math.min(history.length, 50);
  save("pbb.history", history);
}
