// "Open a link in a new tab or window" (reference #24): a right-click on any function link — a mnemonic chip, a suggested
// function, a NEXT link, a row of the Related Functions menu or of the search — offers Open, Open in a new panel and Open in a
// new window; a middle click opens the new panel. A link with data-cmd carries its command; any other is clicked with the panel's
// commands caught (PanelManager.capture), so what it would have run in the panel opens elsewhere instead.
import { t } from "../format";
import { openMenu, type MenuItem } from "../menus";
import type { PanelManager } from "../panels";
import { el, toast } from "../ui";

const LINKS = "[data-cmd], .mn.scr-bl, .scr-fl, .bb-suggested-bar > button, .ds-sug button, .pnext-a, .rfm-row";

/** The function link under `target`. Securities (data-sec) keep their own menu. */
function linkOf(target: EventTarget | null): HTMLElement | null {
  if (!(target instanceof Element) || target.closest("input, textarea, select, [contenteditable]")) return null;
  const n = target.closest<HTMLElement>(LINKS);
  if (!n || (n instanceof HTMLButtonElement && n.disabled)) return null;
  const sec = target.closest("[data-sec]");
  return sec && n.contains(sec) && sec !== n ? null : n;
}

/** The command a link runs: its data-cmd, else what a click on it sends to its panel (null: it sends none). */
function commandOf(mgr: PanelManager, n: HTMLElement): string | null {
  if (n.dataset.cmd) return n.dataset.cmd;
  return mgr.capture(() => n.click());
}

export function installLinkMenu(mgr: PanelManager): void {
  const anchor = el("span", { style: { position: "fixed", width: "0", height: "0", pointerEvents: "none" } });
  document.body.append(anchor);
  const go = (n: HTMLElement, where: "here" | "panel" | "window") => {
    if (where === "here") return void n.click();
    const cmd = commandOf(mgr, n);
    if (cmd === null) return; // not a command (a story, a web page): the click did what it does
    if (where === "panel") mgr.runInNewPanel(cmd);
    else void mgr.runInNewWindow(cmd).then((ok) => { if (!ok) toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)")); });
  };
  document.addEventListener("contextmenu", (e) => {
    if (e.defaultPrevented) return;
    const n = linkOf(e.target);
    if (!n || window.getSelection()?.toString()) return;
    e.preventDefault();
    const items: MenuItem[] = [
      { label: t("Abrir", "Open"), ...(n.dataset.cmd ? { head: n.dataset.cmd } : {}), run: () => go(n, "here") },
      { label: mgr.solo ? t("Abrir em outra janela de painel", "Open in another panel window") : t("Abrir em novo painel", "Open in a new panel"), run: () => go(n, "panel") },
      { label: t("Abrir em nova janela", "Open in a new window"), run: () => go(n, "window") },
    ];
    Object.assign(anchor.style, { left: `${e.clientX}px`, top: `${e.clientY}px` });
    openMenu(anchor, items, { plain: true });
  });
  // the middle button scrolls the page unless its press is taken
  document.addEventListener("mousedown", (e) => { if (e.button === 1 && linkOf(e.target)) e.preventDefault(); });
  document.addEventListener("auxclick", (e) => {
    if (e.button !== 1 || e.defaultPrevented) return;
    const n = linkOf(e.target);
    if (!n) return;
    e.preventDefault();
    go(n, "panel");
  });
}
