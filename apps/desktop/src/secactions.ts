// Securities anywhere on screen, as in the terminal: any element with data-sec="<id>" (W rows, ticker chips, the
// panel header's security, the ribbon's quotes, the story reader's tickers…) opens the security's functions on a
// right-click (by its asset class) and can be dragged onto another panel, which then shows it (panels.ts handles the drop).
import { t } from "./format";
import { relatedFor } from "./shell/relfns";
import { openMenu, type MenuItem } from "./menus";
import { TICKER_DRAG, secLabel, type PanelManager } from "./panels";
import { toast } from "./ui";

const secOf = (node: EventTarget | null) => {
  const n = node instanceof Element ? node.closest<HTMLElement>("[data-sec]") : null;
  return n?.dataset.sec ? { node: n, sec: n.dataset.sec } : null;
};

export function installSecurityActions(mgr: PanelManager) {
  // One invisible anchor at the pointer, so the menu opens where the click was.
  const anchor = document.createElement("span");
  anchor.style.cssText = "position:fixed;width:0;height:0;pointer-events:none";
  document.body.append(anchor);

  document.addEventListener("contextmenu", (e) => {
    if (e.defaultPrevented) return; // the element has its own menu (W groups, tabs)
    const hit = secOf(e.target);
    if (!hit || (e.target as HTMLElement).closest("input, textarea, select")) return;
    e.preventDefault();
    const { sec } = hit;
    const target = mgr.panelOf(hit.node) ?? mgr.active;
    // the functions of its asset class (shell/relfns.ts)
    const items: MenuItem[] = [
      ...relatedFor(sec).map((x, i) => ({ label: `${x.fn.padEnd(9)} ${x.title}`, ...(i ? {} : { head: secLabel(sec) }), run: () => (target ? mgr.run(x.cmd, target) : mgr.runInNewPanel(x.cmd)) })),
      // "Abrir em nova aba" (a tab in this panel) went away with hand-made tabs (2026-11-11): a new panel does that job.
      ...(mgr.solo ? [] : [{ label: t("Abrir em novo painel", "Open in a new panel"), sep: true, run: () => mgr.runInNewPanel(`${sec} DESC`) }]),
      { label: t("Abrir em nova janela", "Open in a new window"), sep: !!mgr.solo, run: () => void mgr.runInNewWindow(`${sec} DESC`).then((ok) => {
          if (!ok) toast(t("Não foi possível abrir a janela (pop-ups bloqueados?)", "Could not open the window (pop-ups blocked?)")); }) },
      ...(target?.s.group ? [{ label: t(`Carregar no grupo ${target.s.group}`, `Load into group ${target.s.group}`), run: () => mgr.broadcast(target, sec) }] : []),
      { label: t("Copiar ticker", "Copy ticker"), run: () => void navigator.clipboard?.writeText(sec).then(() => toast(t(`${sec} copiado`, `${sec} copied`), 1500)) },
    ];
    anchor.style.left = `${e.clientX}px`;
    anchor.style.top = `${e.clientY}px`;
    openMenu(anchor, items, { plain: true });
  });

  // Draggable on first hover (cheaper than marking every element as it is drawn).
  document.addEventListener("mouseover", (e) => {
    const hit = secOf(e.target);
    if (hit && !hit.node.hasAttribute("draggable")) hit.node.draggable = true;
  });
  document.addEventListener("dragstart", (e) => {
    const hit = secOf(e.target);
    if (!hit || !e.dataTransfer || e.dataTransfer.types.includes(TICKER_DRAG)) return; // W rows set their own
    e.dataTransfer.setData(TICKER_DRAG, hit.sec);
    e.dataTransfer.setData("text/plain", hit.sec);
    e.dataTransfer.effectAllowed = "copyMove";
  });
}
