// Detached panel windows: a real OS window inside the Tauri app, a pop-up window in the browser.
// Windows of the app share one origin, so they talk over a BroadcastChannel (group links, close/return, the Launcher).
// The Launcher and its component windows (lpwindows.ts, launcher.ts) are windows of this kind too.
import { isTauri } from "./api";

export const WINDOW_ID = Math.random().toString(36).slice(2);
export const channel: BroadcastChannel | null = "BroadcastChannel" in window ? new BroadcastChannel("pbb-panels") : null;

/** A window's place on the screens (CSS px, the virtual desktop's coordinates: other monitors may be negative). */
export interface WinRect { x: number; y: number; w: number; h: number }

export type WinMsg =
  | { type: "link"; from: string; group: string; security: string }
  | { type: "close"; token: string }                 // main → detached: return the panel
  | { type: "closed"; token: string }                // detached → main: window closed by the user
  | { type: "adopt"; token: string; state: any }     // window → main: move this panel into the main grid
  | { type: "ping" }                                 // main → windows: say where you are
  /** window → main / Launcher: still open, here (every few seconds); a component also says what its window adds (Frame). */
  | { type: "alive"; token: string; rect: WinRect; frame?: Frame }
  | { type: "focus"; token: string }                 // window → main: the user is working in this window
  | { type: "run"; token: string; cmd: string }      // main (bar) → window: run this command line
  | { type: "raise"; token: string }                 // main (bar) → window: come to the front
  | { type: "return" }                               // main → windows: move back into the main window (not components)
  | { type: "adopted"; token: string }               // main → window: the panel is on the desk, close
  /** window → main (the bar): what its navigation row shows for the window in use. */
  | { type: "nav"; token: string; nav: WinNav | null }
  /** main (the bar) → window: do this to your panel. */
  | { type: "act"; token: string; act: "back" | "fwd" | "related" | "fn" | "sec" | "export" | "print" | "help" | "popout" }
  | { type: "lock"; token: string; on: boolean }     // Launcher → component: the view is locked (no moving, resizing or closing)
  | { type: "move"; token: string; rect: WinRect }   // Launcher → component: go to this place (tile, cascade, undo)
  | { type: "minimize"; token: string }              // Launcher → component
  | { type: "lp-ping" }                              // any window → Launcher: are you open?
  | { type: "lp-alive" }                             // Launcher → all: yes (also when it opens)
  | { type: "lp-gone" }                              // Launcher → all: closing
  | { type: "lp-raise" }                             // any window → Launcher: come to the front
  | { type: "lp-close" }                             // any window → Launcher: close (LP OFF)
  | { type: "main-ping" }                            // Launcher, component → main window: are you open?
  | { type: "main-alive" }                           // main window → all: yes
  | { type: "main-raise" }                           // Launcher, component → main window: come to the front
  | { type: "main-run"; cmd: string };               // Launcher → main window: run this command (settings, shell words)

/** The panel of a window, as the bar's navigation row shows it (topbar.ts PanelNav). */
export interface WinNav { security: string | null; fn: string | null; title: string; takesSecurity: boolean; back: boolean; fwd: boolean }

export const post = (m: WinMsg) => channel?.postMessage(m);

/** What a component's window has beyond its rect (componentRect): `l`, `t` where its inside starts (the app's windows have an
 *  invisible resize border), `w`, `h` a browser pop-up's own bars. */
export interface Frame { l: number; t: number; w: number; h: number }
let border = { l: 0, t: 0 };
let outer: { x: number; y: number } | null = null;

/** A component's rect: the corner of the window and the size of its inside — what opening and moving one set. */
export const componentRect = (): WinRect => ({ x: outer?.x ?? window.screenX, y: outer?.y ?? window.screenY, w: window.innerWidth, h: window.innerHeight });
export const componentFrame = (): Frame => (isTauri ? { ...border, w: 0, h: 0 }
  : { l: 0, t: 0, w: Math.max(0, window.outerWidth - window.innerWidth), h: Math.max(0, window.outerHeight - window.innerHeight) });

/** Follow the place of this component's window (the app; a browser pop-up knows its own). */
export async function trackComponent(moved: () => void) {
  if (!isTauri) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  const w = getCurrentWindow();
  const look = async () => {
    const [o, i, k] = await Promise.all([w.outerPosition(), w.innerPosition(), w.scaleFactor()]);
    if (o.x < -30_000 || await w.isMaximized()) return; // minimised windows report -32000
    border = { l: (i.x - o.x) / k, t: (i.y - o.y) / k };
    outer = { x: o.x / k, y: o.y / k };
  };
  await look();
  moved();
  let timer = 0;
  const later = () => {
    clearTimeout(timer);
    timer = window.setTimeout(() => void look().then(moved), 150);
  };
  await w.onMoved(later);
  await w.onResized(later);
}

export const windowRect = (): WinRect => ({ x: window.screenX, y: window.screenY, w: window.outerWidth, h: window.outerHeight });

/** Independent windows, as on the Bloomberg terminal: every panel is a window of its own and the main window shrinks
 *  to a thin bar (command line, workspaces, ribbon). Kept per computer, not synced (it is about this machine's screens). */
export const WINMODE_KEY = "pbb.winmode";
export const winModeOn = (): boolean => {
  try { return localStorage.getItem(WINMODE_KEY) === "true"; } catch { return false; }
};

export async function raiseThisWindow() {
  if (isTauri) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const w = getCurrentWindow();
    await w.unminimize();
    await w.show();
    await w.setFocus();
  } else window.focus();
}

/** Put this window at `rect` (what componentRect() reports): the Launcher's tile / cascade / undo. */
export async function moveThisWindow(rect: WinRect) {
  const w = Math.max(420, Math.round(rect.w)), h = Math.max(300, Math.round(rect.h)), x = Math.round(rect.x), y = Math.round(rect.y);
  if (!isTauri) {
    try {
      window.moveTo(x, y);
      const f = componentFrame();
      window.resizeTo(w + f.w, h + f.h);
    } catch { /* the browser refuses to move it */ }
    return;
  }
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const { LogicalPosition, LogicalSize } = await import("@tauri-apps/api/dpi");
    const win = getCurrentWindow();
    if (await win.isMaximized()) await win.toggleMaximize();
    await win.unminimize();
    await win.setPosition(new LogicalPosition(x, y));
    await win.setSize(new LogicalSize(w, h));
  } catch (e) {
    console.warn("window move:", e);
  }
}

/** Resize this window in place (the Launcher while it shows the sign-in screen). */
export async function resizeThisWindow(w: number, h: number) {
  if (!isTauri) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  const { LogicalSize } = await import("@tauri-apps/api/dpi");
  await getCurrentWindow().setSize(new LogicalSize(w, h));
}

export async function minimizeThisWindow() {
  if (!isTauri) return; // a browser pop-up cannot minimise itself
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  await getCurrentWindow().minimize();
}

/** Where a browser pop-up was before it was made as large as its screen. */
let beforeMax: WinRect | null = null;

/** Maximise / restore this window. */
export async function toggleMaxThisWindow() {
  if (isTauri) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    return getCurrentWindow().toggleMaximize();
  }
  const sc = window.screen as Screen & { availLeft?: number; availTop?: number };
  const to = { x: sc.availLeft ?? 0, y: sc.availTop ?? 0, w: sc.availWidth, h: sc.availHeight };
  const f = componentFrame(), here = componentRect();
  await moveThisWindow(beforeMax ?? { ...to, w: to.w - f.w, h: to.h - f.h });
  beforeMax = beforeMax ? null : here;
}

/** The main window as the thin bar (`on`, `height` px of content) or back at its size from before. */
export async function setMainWindowBar(on: boolean, height = 0) {
  if (!isTauri) return; // a browser tab keeps its size: the bar sits at its top
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  const { LogicalSize } = await import("@tauri-apps/api/dpi");
  const w = getCurrentWindow();
  if (on) {
    if (await w.isMaximized()) await w.toggleMaximize();
    try { localStorage.setItem(`${WINMODE_KEY}.size`, JSON.stringify({ w: window.innerWidth, h: window.innerHeight })); } catch { /* storage unavailable */ }
    await w.setMinSize(new LogicalSize(600, height));
    await w.setSize(new LogicalSize(window.innerWidth, height));
  } else {
    let prev = { w: 1600, h: 960 };
    try { prev = { ...prev, ...JSON.parse(localStorage.getItem(`${WINMODE_KEY}.size`) ?? "{}") }; } catch { /* default size */ }
    await w.setMinSize(new LogicalSize(900, 600));
    await w.setSize(new LogicalSize(Math.max(900, prev.w), Math.max(600, prev.h)));
  }
}

/** Whether a point is on one of the screens now (a saved place on a monitor since unplugged is not). */
export async function onScreen(at: { x: number; y: number }): Promise<boolean> {
  try {
    const { availableMonitors } = await import("@tauri-apps/api/window");
    return (await availableMonitors()).some((m) => {
      const k = m.scaleFactor || 1, x0 = m.position.x / k, y0 = m.position.y / k;
      return at.x >= x0 - 16 && at.y >= y0 - 16 && at.x < x0 + m.size.width / k - 40 && at.y < y0 + m.size.height / k - 40;
    });
  } catch {
    return true;
  }
}

/** Open a panel window; `at` puts it at that screen position (workspaces remember where their windows were). */
export async function openPanelWindow(token: string, title: string, width = 960, height = 620, at?: { x: number; y: number }): Promise<boolean> {
  const url = `index.html?solo=${encodeURIComponent(token)}`;
  if (isTauri) {
    const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
    const place = at && (await onScreen(at)) ? { x: Math.round(at.x), y: Math.round(at.y) } : {};
    // Undecorated like the main window: titlebar.ts draws the same bar (shadow keeps native edge resizing).
    const w = new WebviewWindow(`panel-${token}`, { url, title, width, height, ...place, minWidth: 420, minHeight: 300, backgroundColor: "#000000",
                                                     decorations: false, shadow: true });
    return await new Promise((ok) => {
      w.once("tauri://created", () => ok(true));
      w.once("tauri://error", () => ok(false));
    });
  }
  const place = at ? `,left=${Math.round(at.x)},top=${Math.round(at.y)}` : "";
  return !!window.open(url, `pbb-${token}`, `popup=yes,width=${Math.round(width)},height=${Math.round(height)}${place}`);
}

/** A component of a locked view: the user can neither move nor resize its window (the app; a browser's pop-up cannot be held). */
export async function lockThisWindow(on: boolean) {
  if (!isTauri) return;
  const { getCurrentWindow } = await import("@tauri-apps/api/window");
  await getCurrentWindow().setResizable(!on).catch((e) => console.warn("lock window:", e));
}

export async function closeThisWindow() {
  if (isTauri) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().close();
  } else window.close();
}
