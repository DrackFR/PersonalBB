// The product's name and mark (PersonalBB, 2026-12-12). One place for both, so the title bar, the top bar, the splash and
// the sign-in screen agree. Data folders, the worker package, environment variables and the updater identity keep
// their PersonalBB names (they are identifiers, not branding).
import { el } from "../ui";

export const APP_NAME = "PersonalBB";

/** The mark: a shield with a watching eye, drawn in currentColor. */
export function brandMark(size = 16): HTMLElement {
  const s = el("span", { class: "brand-mark", "aria-hidden": "true" });
  s.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" focusable="false">` +
    `<path d="M8 1.5l5.5 2.2v4.1c0 3.2-2.2 5.7-5.5 6.7-3.3-1-5.5-3.5-5.5-6.7V3.7z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>` +
    `<circle cx="8" cy="7.6" r="1.9" fill="currentColor"/></svg>`;
  return s;
}

/** Mark + wordmark, as in the top bar. */
export function brandLockup(size = 16): HTMLElement {
  return el("span", { class: "brand" }, brandMark(size), el("span", { class: "brand-name" }, APP_NAME));
}
