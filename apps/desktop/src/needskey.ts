// "Needs a key" states as a small card with a button that opens SOURCES at the right provider (the connector's id:
// "finnhub", "anthropic", "fred"…; SOURCES expands that card). Replaces the amber sentence that told the user to go
// find SOURCES. Callers pass `run` (their View.run) so the command opens in their own panel; without it the main
// window runs it (the same event the notices use).
import "./needskey.css";
import { t } from "./format";
import { NOTIFY_OPEN } from "./notify";
import { el } from "./ui";

/** The command that opens SOURCES with this connector's card expanded. */
export const sourcesCommand = (provider: string): string => (/^[a-z0-9_-]{2,24}$/i.test(provider) ? `SOURCES ${provider.toUpperCase()}` : "SOURCES");

export interface NeedsKeyOpts {
  /** Runs the command in the caller's panel (View.run); default: the main window. */
  run?: (cmd: string) => void;
  /** One line under the title: what the key unlocks. */
  why?: string;
  /** Inline chip instead of a block (status lines, toolbars). */
  compact?: boolean;
  /** Extra class (placement in the caller's layout). */
  class?: string;
}

const KEY_ICON = '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5.5" cy="10.5" r="2.5"/><path d="M7.4 8.6 13 3m-2 2 1.8 1.8M9.5 6.5l1.5 1.5"/></svg>';

/** A card "Needs key · <label>" with an "Open SOURCES" button for `provider` (a connector id). */
export function needsKeyCard(provider: string, label: string, opts: NeedsKeyOpts = {}): HTMLElement {
  const cmd = sourcesCommand(provider);
  const go = () => (opts.run ? opts.run(cmd) : dispatchEvent(new CustomEvent(NOTIFY_OPEN, { detail: cmd })));
  const icon = el("span", { class: "nk-ico" });
  icon.innerHTML = KEY_ICON;
  const open = el("button", { type: "button", class: opts.compact ? "nk-go compact" : "btn sm nk-go", title: t(`Abrir ${cmd}`, `Open ${cmd}`), onclick: go },
    t("Abrir SOURCES", "Open SOURCES"));
  return el("div", { class: `nk${opts.compact ? " compact" : ""}${opts.class ? ` ${opts.class}` : ""}`, role: "status" },
    icon,
    el("div", { class: "nk-txt" },
      el("b", {}, t(`Precisa de chave · ${label}`, `Needs a key · ${label}`)),
      opts.why && !opts.compact ? el("span", { class: "nk-why" }, opts.why) : null),
    open);
}
