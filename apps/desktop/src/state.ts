// Small persisted settings + command history. localStorage is a per-viewer
// convenience only; every access is guarded so the app works without it.

export interface Settings {
  lang: "pt" | "en";
  tz: string;
  aliases: boolean;
  layout: "2x2" | "1p2" | "3x1" | "1" | "auto";
  theme: "terminal" | "slate";
  fontSource: "default" | "file" | "system";
  fontName: string;
}

export const settings: Settings = {
  lang: "pt",
  tz: "America/Sao_Paulo",
  aliases: false,
  layout: "2x2",
  theme: "terminal",
  fontSource: "default",
  fontName: "",
  ...load("pbb.settings", {}),
};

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
