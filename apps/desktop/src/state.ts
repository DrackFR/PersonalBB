// Small persisted settings + command history. localStorage is a per-viewer
// convenience only; every access is guarded so the app works without it.

/** Text roles that can each get their own font (FONTS; see fonts.ts and "font roles" in styles.css). */
export type FontRole = "body" | "head" | "num" | "cmd" | "fixed";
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
  /** Two themes (2026-11-06): "classic" = The Terminal (the default, the design every screen follows) and "dark" =
   *  Alternative Terminal (the same design in its black, grey and blue palette). */
  theme: "classic" | "dark";
  /** Panel tab strip: grey (default) or black (:tabs grey|black, Options → Settings). */
  tabStrip?: "grey" | "black";
  /** Shell generation the settings were last migrated to (2 = modern shell: top bar, workspaces, "modern" theme). */
  shell?: number;
  /** Per-role fonts; a missing role (or source "default") inherits: body from the theme, the others from body. */
  fonts: Partial<Record<FontRole, RoleFont>>;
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
  theme: "classic",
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

// Themes: only The Terminal ("classic") and Alternative Terminal ("dark") remain (2026-11-06). Any other saved theme
// (modern, modern-light, terminal, navy, slate…) becomes The Terminal, so the page never loads a data-theme that has
// no styles.
if (settings.theme !== "classic" && settings.theme !== "dark") {
  settings.theme = "classic";
  save("pbb.settings", settings);
}
// Modern shell (Etapa 1, 2026-10-31): once per profile the theme switches to "modern"; the user can pick another
// theme again from the top bar (moon icon) or :theme, and that choice then stays.
// The same run marks the workspaces as legacy (pbb.wsLegacy): views were saved only on "Save View" then, so the
// first automatic store on a workspace switch must not overwrite the saved entry (see storeCurrent in main.ts).
if (settings.shell !== 2) {
  save("pbb.wsLegacy", true);
  settings.theme = "classic";
  settings.shell = 2;
  save("pbb.settings", settings);
}
// Development only: ?theme=<name> opens in that theme without saving it (headless screenshots of each theme).
if (import.meta.env?.DEV) {  // ?. : undefined outside Vite (node unit tests)
  const q = new URLSearchParams(location.search).get("theme");
  if (q === "classic" || q === "dark") settings.theme = q;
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
