// Theme access for code that draws its own colours (canvas, SVG built in TS, lightweight-charts options).
// CSS never needs this: it reads the tokens of design/tokens.css directly. Rules for the whole app:
//   - never test the theme name to pick a colour, and never hard-code a hex in a function file: read a token;
//   - anything painted from tokens at creation time (a canvas, a chart) repaints through onThemeChange().
import { saveSettings, settings } from "../state";

/** Two themes since 2026-12-12 (user decision): "dark" is Moderno (the Moderno look), "classic" is Clássico (the terminal
 *  look as it was before it, frozen in design/classic/*.css). "light" is no longer a theme the user can choose: it is the
 *  paper palette the exports force for a moment (tear sheets, panel export), built on the modern rules. */
export type Theme = "dark" | "classic" | "light";

const root = () => document.documentElement;

export const theme = (): Theme => { const v = root().dataset.theme; return v === "light" || v === "classic" ? v : "dark"; };
export const isClassic = (): boolean => theme() === "classic";
export const isLight = (): boolean => theme() === "light";

/** Current value of a design token ("--up" or "up"), trimmed; `fallback` when it is not defined. */
export function cssVar(name: string, fallback = ""): string {
  const v = getComputedStyle(root()).getPropertyValue(name.startsWith("--") ? name : `--${name}`).trim();
  return v || fallback;
}

/** Several tokens at once: tokens("up", "down") → { up: "#…", down: "#…" }. */
export function tokens<K extends string>(...names: K[]): Record<K, string> {
  const cs = getComputedStyle(root());
  return Object.fromEntries(names.map((n) => [n, cs.getPropertyValue(`--${n}`).trim()])) as Record<K, string>;
}

/** The categorical series palette (--series-1 … --series-8) for multi-line charts. */
export function seriesColors(): string[] {
  const cs = getComputedStyle(root());
  return Array.from({ length: 8 }, (_, i) => cs.getPropertyValue(`--series-${i + 1}`).trim()).filter(Boolean);
}

/** `color` at `alpha` (0–1) as a CSS colour, for canvas fills and lightweight-charts series. A literal colour (#rgb,
 *  #rrggbb, rgb(), rgba() — what tokens() returns) becomes plain rgba(), which lightweight-charts can parse (it throws on
 *  color-mix()); anything else (var(), a name) falls back to color-mix(), fine for canvas and CSS. */
export function withAlpha(color: string, alpha: number): string {
  const x = color.trim().toLowerCase();
  const a = Math.min(1, Math.max(0, alpha));
  const h = /^#([0-9a-f]{3}|[0-9a-f]{6})$/.exec(x);
  if (h) {
    const n = parseInt(h[1].length === 3 ? [...h[1]].map((d) => d + d).join("") : h[1], 16);
    return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${Math.round(a * 1000) / 1000})`;
  }
  const m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[,/]\s*([\d.]+)(%?))?\s*\)$/.exec(x);
  if (m) {
    const base = m[4] === undefined ? 1 : Number(m[4]) / (m[5] ? 100 : 1);
    return `rgba(${m[1]}, ${m[2]}, ${m[3]}, ${Math.round(Math.min(1, base) * a * 1000) / 1000})`;
  }
  return `color-mix(in srgb, ${color} ${Math.round(a * 100)}%, transparent)`;
}

/** The options every lightweight-charts chart starts from (background, text, grid, borders) in the current theme. */
export function chartTheme() {
  const c = tokens("chart-bg", "chart-grid", "chart-axis", "border", "text-muted");
  return {
    layout: { background: { color: c["chart-bg"] }, textColor: c["chart-axis"], fontFamily: cssVar("--mono") || "monospace" },
    grid: { vertLines: { color: c["chart-grid"] }, horzLines: { color: c["chart-grid"] } },
    rightPriceScale: { borderColor: c.border },
    timeScale: { borderColor: c.border },
  };
}

/** Runs `fn` whenever the theme or the colour-blind palette changes; returns the function that stops it. */
export function onThemeChange(fn: () => void): () => void {
  const mo = new MutationObserver(() => fn());
  mo.observe(root(), { attributes: true, attributeFilter: ["data-theme", "data-palette"] });
  return () => mo.disconnect();
}

/** Window event fired by setTheme (detail: the new theme) before it saves. */
export const THEME_SET = "pbb:theme-set";

/** Applies and saves a theme (the top bar toggle, :theme, the settings screen all end here). */
export function setTheme(th: Theme) {
  if (th === "dark") th = "classic"; // Moderno was removed (2026-12-12): Clássico is the only theme
  settings.theme = th;
  root().dataset.theme = th;
  // appearance.ts drops a colour theme built on the other base (synchronous, so the save below keeps both).
  window.dispatchEvent(new CustomEvent(THEME_SET, { detail: th }));
  saveSettings();
}
