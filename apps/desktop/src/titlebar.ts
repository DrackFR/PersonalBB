// Custom window title bar for the Tauri shell (main window, popped-out ?solo= windows, the settings window): a slim
// strip in the desk colour with "PERSONALBB: <context>" in small muted text on the left and quiet minimise,
// maximise / restore and close icons on the right (close turns red on hover). In the main window the workspace tab
// strip (shell/wstabs.ts) is mounted into the bar with mountTitlebarContent() and replaces the text: the tabs are the
// title bar (charcoal, with the Launcher button and "≡ Options" of topbar.ts before the window buttons — □ ×), its
// empty space still drags the window. The bar's own "≡" (the active panel's options and the app's actions) then hides,
// as ≡ Options lists them; it stays on the sign-in screen and in windows without the shell's rows (settings).
//  * The windows are undecorated: tauri.conf.json ("decorations": false, "shadow": true) and windows.ts (pop-outs).
//  * Moving: data-tauri-drag-region="deep" on the bar. Tauri's drag.js turns a mousedown on the bar or the title
//    into start_dragging, which enters the native move loop (Aero Snap to edges and corners, dragging a maximised
//    window down restores it), and a double-click into internal_toggle_maximize. BUTTONs never start a drag.
//  * Resizing: native. tao keeps WS_THICKFRAME/WS_MAXIMIZEBOX on undecorated windows (Win+arrows keep working),
//    the shadow puts the left/right/bottom resize borders outside the client area and tauri-runtime-wry adds a
//    resize strip along the top edge.
//  * In a plain browser (Vite dev) nothing renders, except the dev-only preview `?titlebar=preview`
//    (`?titlebar=preview-max` starts with the restore icon), whose buttons do nothing.
//  * main.ts names the context with setTitlebarLabel() (workspace, or the popped-out panel).
import "./titlebar.css";
import "./design/classic/titlebar.css";
import { isTauri } from "./api";
import { t } from "./format";
import { closeMenu, openMenu, type MenuItem } from "./menus";
import { toast } from "./ui";
import { APP_NAME } from "./shell/brand";


const svg = (body: string, crisp = true) =>
  `<svg width="10" height="10" viewBox="0 0 10 10" fill="none" stroke="currentColor" stroke-width="1" ` +
  `shape-rendering="${crisp ? "crispEdges" : "geometricPrecision"}" aria-hidden="true" focusable="false">${body}</svg>`;

// Quiet 10 px glyphs: menu, minimise, maximise / restore, close.
const GLYPHS = {
  menu: svg('<path d="M0 2.5h10M0 5.5h10M0 8.5h10"/>'),
  min: svg('<path d="M0 5.5h10"/>'),
  max: svg('<rect x="0.5" y="0.5" width="9" height="9"/>'),
  restore: svg('<path d="M2.5 2.5v-2h7v7h-2"/><rect x="0.5" y="2.5" width="7" height="7"/>'),
  close: svg('<path d="M0.5 0.5l9 9M9.5 0.5l-9 9"/>', false),
};

/** "PERSONALBB: <context>" in the bar (the workspace, or the popped-out panel). */
export function setTitlebarLabel(context: string): void {
  const title = document.querySelector("#titlebar .titlebar-title");
  if (title) title.textContent = context ? `${APP_NAME.toUpperCase()}: ${context}` : APP_NAME.toUpperCase();
}

/** Put `node` (the workspace tab strip) into the title bar, between the title and the window buttons; the title text
 *  then hides (it comes back on the sign-in screen, where the tabs are hidden). False outside the Tauri app (no bar):
 *  the caller shows `node` in the page instead. */
export function mountTitlebarContent(node: HTMLElement): boolean {
  const bar = document.getElementById("titlebar");
  if (!bar) return false;
  bar.querySelector(".titlebar-content")?.remove();
  const box = document.createElement("div");
  box.className = "titlebar-content";
  box.append(node);
  bar.insertBefore(box, bar.querySelector(".titlebar-btns"));
  bar.classList.add("has-content");
  document.body.classList.add("titlebar-tabs");
  return true;
}

let menuItems: (() => MenuItem[]) | null = null;

/** main.ts hands over the app actions once the panel manager exists (boot splash: only "Reload"). */
export function setTitlebarMenu(items: () => MenuItem[]): void {
  menuItems = items;
}

/** The same items for ≡ Options (topbar.ts). */
export const titlebarMenuItems = (): MenuItem[] => menuItems?.() ?? [];

function button(kind: "menu" | "min" | "max" | "close", label: string): HTMLButtonElement {
  const b = document.createElement("button");
  b.type = "button";
  b.className = `titlebar-btn titlebar-btn-${kind}`;
  b.tabIndex = -1; // like the native caption buttons: never steals focus from the command line
  b.title = label;
  b.setAttribute("aria-label", label);
  b.innerHTML = GLYPHS[kind];
  b.addEventListener("mousedown", (e) => e.preventDefault());
  return b;
}

function showMenu(anchor: HTMLElement) {
  const items = menuItems?.() ?? [];
  openMenu(anchor, items.length ? items : [{ label: t("Recarregar a janela", "Reload window"), run: () => location.reload() }]);
  // Above the boot splash / sign-in screen, which start below the bar.
  const node = document.body.lastElementChild;
  if (node?.classList.contains("menu")) node.classList.add("titlebar-menu");
}

function fail(e: unknown) {
  const msg = e instanceof Error ? e.message : String(e);
  console.warn("titlebar:", msg);
  toast(t(`Janela: ${msg}`, `Window: ${msg}`));
}

/** Renders the bar as the first child of <body> inside the Tauri app (no-op in a plain browser). Safe to call
 *  before the worker is up: the bar must work during the boot splash and the sign-in screen. */
export function installTitlebar(): void {
  const flag = import.meta.env.DEV ? new URLSearchParams(location.search).get("titlebar") ?? "" : "";
  const preview = import.meta.env.DEV && !isTauri && flag.startsWith("preview");
  if ((!isTauri && !preview) || document.getElementById("titlebar")) return;

  const bar = document.createElement("div");
  bar.id = "titlebar";
  bar.className = "titlebar";
  bar.setAttribute("data-tauri-drag-region", "deep");
  const title = document.createElement("span");
  title.className = "titlebar-title";
  title.textContent = APP_NAME.toUpperCase();
  // "≡" (Options) beside the window buttons: the active panel's options and the app's actions.
  const menu = button("menu", t("Opções", "Options"));
  const min = button("min", t("Minimizar", "Minimize"));
  const max = button("max", t("Maximizar", "Maximize"));
  const close = button("close", t("Fechar", "Close"));
  const btns = document.createElement("div");
  btns.className = "titlebar-btns";
  btns.append(menu, min, max, close);
  bar.append(title, btns);
  document.body.prepend(bar);
  document.body.classList.add("titlebar-on");

  menu.addEventListener("click", () => showMenu(menu));
  // drag.js stops a drag-region mousedown before any document listener sees it, so outside-click closers (menus,
  // function picker, column picker, popovers) would never run: close an open menu here (capture phase) and replay
  // a plain mousedown on <body> for the others (drag.js ignores it: no drag region in its path). Buttons are left
  // alone; the menu button is handled by openMenu, which toggles.
  bar.addEventListener("mousedown", (e) => {
    const tg = e.target as Element;
    // the window buttons, and the tab strip's own controls (tabs, +, ▾, the rename field), act like page elements
    if (tg.closest(".titlebar-btn, .titlebar-content button, .titlebar-content input, .titlebar-content [data-tauri-drag-region='false']")) return;
    closeMenu();
    document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    (document.activeElement as HTMLElement | null)?.blur?.();
  }, true);

  let maximized = false;
  const paintMax = (on: boolean) => {
    maximized = on;
    max.innerHTML = on ? GLYPHS.restore : GLYPHS.max;
    const label = on ? t("Restaurar", "Restore") : t("Maximizar", "Maximize");
    max.title = label;
    max.setAttribute("aria-label", label);
  };

  if (preview) {
    paintMax(flag === "preview-max");
    max.addEventListener("click", () => paintMax(!maximized));
    return;
  }
  void wire(min, max, close, paintMax);
}

async function wire(min: HTMLButtonElement, max: HTMLButtonElement, close: HTMLButtonElement, paintMax: (on: boolean) => void) {
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const w = getCurrentWindow();
    min.addEventListener("click", () => w.minimize().catch(fail));
    max.addEventListener("click", () => w.toggleMaximize().catch(fail));
    close.addEventListener("click", () => w.close().catch(fail));
    // Taskbar / Alt+Tab title follows document.title (main.ts names popped-out windows after their panel).
    const tag = document.querySelector("title");
    if (tag) new MutationObserver(() => w.setTitle(document.title || APP_NAME).catch(() => {}))
      .observe(tag, { childList: true, characterData: true, subtree: true });
    // The maximise / restore icon follows the real window state (buttons, double-click, Aero Snap, Win+arrows).
    let pending = 0;
    const sync = () => {
      const mine = ++pending;
      w.isMaximized().then((on) => mine === pending && paintMax(on)).catch(() => {});
    };
    sync();
    await w.onResized(sync);
  } catch (e) {
    fail(e);
  }
}

// Installed as soon as this module evaluates: main.ts imports it before ./functions, so the undecorated window keeps
// a way to be moved, minimised and closed even if a later module fails to load.
installTitlebar();
