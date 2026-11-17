// Small persisted settings + command history. localStorage is a per-viewer
// convenience only; every access is guarded so the app works without it.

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
  /** Two themes (UI rewrite, 2026-11-11): "dark" (default) and "light"; design/tokens.css holds their palettes. */
  theme: "dark" | "light";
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
  tabShape?: "rounded" | "cut" | "square" | "pill" | "underline";
  /** Corners of panels, cards, buttons, fields and menus: "square" removes every rounding (appearance.ts). */
  corners?: "rounded" | "square";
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
   *  they stay in the monospaced default text. Which face: the "prose" role of fonts (appearance.ts, fonts.ts). */
  proseFont?: boolean;
  /** Row height of tables and lists: "compact" | "comfortable"; unset = the standard look (appearance.ts, --row-h). */
  density?: "compact" | "comfortable";
  /** Brief green/red cell flash when a price ticks (ui.ts flashTick, td.flash-up/down): undefined = on, false = none. */
  tickFlash?: boolean;
  /** Legacy single font (before per-role fonts); read once by the migration below, no longer written. */
  fontSource?: "default" | "file" | "system";
  fontName?: string;
}

export const settings: Settings = {
  lang: "pt",
  tz: "America/Sao_Paulo",
  aliases: false,
  layout: "2x2",
  snap: false,
  theme: "dark",
  ...load("pbb.settings", {}),
} as Settings;

// Fonts: the single font of earlier versions (fontSource/fontName; file in IndexedDB key "user") becomes the
// default-text role. The fixed role inherits default text, so it keeps prefixing the fixed stack as --font-user did.
if (!settings.fonts || typeof settings.fonts !== "object") {
  settings.fonts = {};
  const src = settings.fontSource, name = (settings.fontName ?? "").trim();
  if (src === "file" || (src === "system" && name)) settings.fonts.body = { source: src, name };
  delete settings.fontSource;
  delete settings.fontName;
}

// Themes: "dark" and "light" (2026-11-11). Every earlier name (classic, terminal, navy, modern…) becomes "dark";
// "modern-light" becomes "light".
if (settings.theme !== "dark" && settings.theme !== "light") {
  settings.theme = (settings.theme as string) === "modern-light" ? "light" : "dark";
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
// Development only: ?theme=dark|light opens in that theme without saving it (headless screenshots of each theme).
if (import.meta.env?.DEV) {  // ?. : undefined outside Vite (node unit tests)
  const q = new URLSearchParams(location.search).get("theme");
  if (q === "dark" || q === "light") settings.theme = q;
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

export function saveSettings() {
  save("pbb.settings", settings);
}

export function pushHistory(cmd: string) {
  const i = history.indexOf(cmd);
  if (i >= 0) history.splice(i, 1);
  history.unshift(cmd);
  history.length = Math.min(history.length, 50);
  save("pbb.history", history);
}
