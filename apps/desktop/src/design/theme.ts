// Theme access for code that draws its own colours (canvas, SVG built in TS, lightweight-charts options).
// CSS never needs this: it reads the tokens of design/tokens.css directly. Rules for the whole app:
//   - never test the theme name to pick a colour, and never hard-code a hex in a function file: read a token;
//   - anything painted from tokens at creation time (a canvas, a chart) repaints through onThemeChange().
import { saveSettings, settings } from "../state";

export type Theme = "dark" | "light";

const root = () => document.documentElement;

export const theme = (): Theme => (root().dataset.theme === "light" ? "light" : "dark");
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

/** `color` at `alpha` (0–1) as a CSS colour, for canvas fills: works with any token value. */
export const withAlpha = (color: string, alpha: number): string => `color-mix(in srgb, ${color} ${Math.round(alpha * 100)}%, transparent)`;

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
  settings.theme = th;
  root().dataset.theme = th;
  // appearance.ts drops a colour theme built on the other base (synchronous, so the save below keeps both).
  window.dispatchEvent(new CustomEvent(THEME_SET, { detail: th }));
  saveSettings();
}
