// The Launchpad's windows, for whoever opens them (the main window's LP / BLP, the Launcher itself, a component):
//  * openLauncher(): the Launcher, a small window of its own (index.html?launcher=1, launcher.ts) — never part of the main
//    window. Asking again brings it to the front.
//  * openLpWindow(): a component — one panel in a window of its own (index.html?solo=lp-…), with its own title row and no
//    terminal rows (shell/lpwin.css, main.ts). It belongs to no window: closing the main window leaves it open (main.rs).
// In the Tauri app they are OS windows; in a browser, pop-ups.
import { isTauri } from "./api";
import { ctxToCommand } from "./command";
import { t } from "./format";
import { type Area, type LpPanel, type LpWin, isLpToken, newLpToken, placeNew } from "./lpwin-core";
import { load, save } from "./state";
import type { Ctx } from "./types";
import { channel, onScreen, openPanelWindow, post, type WinMsg, type WinRect } from "./windows";

export const LAUNCHER_LABEL = "launcher";
/** Where the Launcher was (CSS px), and the size a function's component had last. */
export const LP_POS_KEY = "pbb.lp.pos", LP_SIZES_KEY = "pbb.lp.sizes";
export const LP_LOCK_KEY = "pbb.lp.locked", LP_DOCK_KEY = "pbb.lp.dock";
export const LP_DEFAULT = { w: 620, h: 58 };
const COMPONENT = { w: 820, h: 560 };

export const soloKey = (token: string) => `pbb.solo.${token}`;
export const lpDockOn = () => load<boolean>(LP_DOCK_KEY, true) !== false;

/** Forget a component: its panel and the security it used last. */
export function dropComponent(token: string) {
  if (!isLpToken(token)) return;
  try {
    localStorage.removeItem(soloKey(token));
    localStorage.removeItem(`pbb.lastSecurity.solo.${token}`);
  } catch { /* storage unavailable */ }
}

/** The screen this window is on, without the taskbar. */
export function screenArea(): Area {
  const sc = window.screen as Screen & { availLeft?: number; availTop?: number };
  return { x: sc.availLeft ?? 0, y: sc.availTop ?? 0, w: sc.availWidth || 1440, h: sc.availHeight || 860 };
}

// ------------------------------------------------------------------------------------------------------- the Launcher
let popup: Window | null = null;

/** Open the Launcher, or bring it to the front. False when the window could not open (browser pop-ups blocked). */
export async function openLauncher(): Promise<boolean> {
  const a = screenArea();
  const at = load<{ x: number; y: number; w?: number } | null>(LP_POS_KEY, null);
  const w = LP_DEFAULT.w, x = at ? at.x : a.x + a.w - w - 24, y = at ? at.y : a.y + 24;
  if (!isTauri) {
    if (popup && !popup.closed) {
      popup.focus();
      return true;
    }
    popup = window.open("index.html?launcher=1", "pbb-launcher", `popup=yes,width=${Math.max(w, at?.w ?? 0)},height=${LP_DEFAULT.h},left=${Math.round(x)},top=${Math.round(y)}`);
    popup?.focus();
    return !!popup;
  }
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  const open = await WebviewWindow.getByLabel(LAUNCHER_LABEL);
  if (open) {
    await open.show();
    await open.unminimize().catch(() => {});
    await open.setFocus().catch(() => {});
    return true;
  }
  const place = await onScreen({ x, y }) ? { x: Math.round(x), y: Math.round(y) } : { x: Math.round(a.x + a.w - w - 24), y: Math.round(a.y + 24) };
  // See-through, so the component list and the menus can hang below the bar: the window only grows while one is open.
  const win = new WebviewWindow(LAUNCHER_LABEL, { url: "index.html?launcher=1", dragDropEnabled: false, title: "Launchpad", ...place, width: w, height: LP_DEFAULT.h,
                                                  decorations: false, transparent: true, shadow: false, resizable: false, maximizable: false });
  return new Promise((ok) => {
    void win.once("tauri://created", () => ok(true));
    void win.once("tauri://error", () => ok(false));
  });
}

/** LP OFF, from any window. */
export const closeLauncher = () => post({ type: "lp-close" });

/** Ask over the channel and wait for the answer (`false` after `ms`). */
export function ask(question: WinMsg, answer: (m: WinMsg) => boolean, ms = 400): Promise<boolean> {
  if (!channel) return Promise.resolve(false);
  return new Promise((ok) => {
    const done = (v: boolean) => {
      clearTimeout(timer);
      channel!.removeEventListener("message", on);
      ok(v);
    };
    const on = (e: MessageEvent<WinMsg>) => { if (answer(e.data)) done(true); };
    const timer = setTimeout(() => done(false), ms);
    channel!.addEventListener("message", on);
    post(question);
  });
}

/** The main window ("the Terminal"): to the front, or opened again after it was closed. */
export async function openTerminal(): Promise<boolean> {
  if (isTauri) {
    const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
    const main = await WebviewWindow.getByLabel("main");
    if (main) {
      await main.show();
      await main.unminimize().catch(() => {});
      await main.setFocus().catch(() => {});
      return true;
    }
    const win = new WebviewWindow("main", { url: "index.html", dragDropEnabled: false, title: "PersonalBB Terminal", width: 1600, height: 960, minWidth: 900, minHeight: 600, maximized: true,
                                            decorations: false, shadow: true, backgroundColor: "#000000" });
    return new Promise((ok) => {
      void win.once("tauri://created", () => ok(true));
      void win.once("tauri://error", () => ok(false));
    });
  }
  if (await ask({ type: "main-ping" }, (m) => m.type === "main-alive")) {
    post({ type: "main-raise" });
    try { (window.opener as Window | null)?.focus(); } catch { /* another origin */ }
    return true;
  }
  return !!window.open("index.html", "_blank");
}

// ------------------------------------------------------------------------------------------------------- components
export const componentPanel = (ctx: Ctx | null, from: Partial<LpPanel> = {}): LpPanel =>
  ({ group: null, pinned: false, back: [], ...from, id: 1, ctx, detached: undefined, float: undefined, z: undefined });

/** Size for a new component: the one this function's component had last, else the usual one, never more than the screen. */
export function componentSize(fn: string | undefined, a: Area): { w: number; h: number } {
  const s = fn ? load<Record<string, { w: number; h: number }>>(LP_SIZES_KEY, {})[fn] : undefined;
  return { w: Math.min(s?.w ?? COMPONENT.w, a.w - 16), h: Math.min(s?.h ?? COMPONENT.h, a.h - 16) };
}

/** Open a component window; its panel is stored first, as the window reads it when it starts. */
export async function openLpWindow(win: LpWin): Promise<boolean> {
  save(soloKey(win.token), [win.panel]);
  const ctx = win.panel.ctx;
  const ok = await openPanelWindow(win.token, ctx ? ctxToCommand(ctx) : t("Componente", "Component"), win.rect.w, win.rect.h, { x: win.rect.x, y: win.rect.y });
  if (!ok) dropComponent(win.token);
  return ok;
}

/** A component for `ctx` on this screen, away from `others`. */
export function newComponent(ctx: Ctx, others: WinRect[], area: Area, from: Partial<LpPanel> = {}): LpWin {
  return { token: newLpToken(), panel: componentPanel(ctx, from), rect: placeNew(componentSize(ctx.fn, area), others, area) };
}
