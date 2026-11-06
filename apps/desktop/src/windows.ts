// Detached panel windows: a real OS window inside the Tauri app, a pop-up window in the browser.
// Windows of the app share one origin, so they talk over a BroadcastChannel (group links, close/return).
import { isTauri } from "./api";

export const WINDOW_ID = Math.random().toString(36).slice(2);
export const channel: BroadcastChannel | null = "BroadcastChannel" in window ? new BroadcastChannel("pbb-panels") : null;

/** A window's place on the screens (CSS px, the virtual desktop's coordinates: other monitors may be negative). */
export interface WinRect { x: number; y: number; w: number; h: number }

export type WinMsg =
  | { type: "link"; from: string; group: string; security: string }
  | { type: "close"; token: string }      // main → detached: return the panel
  | { type: "closed"; token: string }     // detached → main: window closed by the user
  | { type: "adopt"; token: string; state: any } // window → main: move this panel into the main grid
  | { type: "ping" }                               // main → windows: say where you are
  | { type: "alive"; token: string; rect: WinRect } // window → main: still open, here (every few seconds)
  | { type: "focus"; token: string }               // window → main: the user is working in this window
  | { type: "run"; token: string; cmd: string }    // main (bar) → window: run this command line
  | { type: "raise"; token: string }               // main (bar) → window: come to the front
  | { type: "return" };                            // main → windows: move back into the main window

export const post = (m: WinMsg) => channel?.postMessage(m);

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
async function onScreen(at: { x: number; y: number }): Promise<boolean> {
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

export async function closeThisWindow() {
  if (isTauri) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().close();
  } else window.close();
}
