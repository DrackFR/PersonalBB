// Detached panel windows: a real OS window inside the Tauri app, a pop-up window in the browser.
// Windows of the app share one origin, so they talk over a BroadcastChannel (group links, close/return).
import { isTauri } from "./api";

export const WINDOW_ID = Math.random().toString(36).slice(2);
export const channel: BroadcastChannel | null = "BroadcastChannel" in window ? new BroadcastChannel("pbb-panels") : null;

export type WinMsg =
  | { type: "link"; from: string; group: string; security: string }
  | { type: "close"; token: string }      // main → detached: return the panel
  | { type: "closed"; token: string }     // detached → main: window closed by the user
  | { type: "adopt"; token: string; state: any }; // window → main: move this panel into the main grid

export const post = (m: WinMsg) => channel?.postMessage(m);

export async function openPanelWindow(token: string, title: string, width = 960, height = 620): Promise<boolean> {
  const url = `index.html?solo=${encodeURIComponent(token)}`;
  if (isTauri) {
    const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
    // Undecorated like the main window: titlebar.ts draws the same bar (shadow keeps native edge resizing).
    const w = new WebviewWindow(`panel-${token}`, { url, title, width, height, minWidth: 420, minHeight: 300, backgroundColor: "#000000",
                                                     decorations: false, shadow: true });
    return await new Promise((ok) => {
      w.once("tauri://created", () => ok(true));
      w.once("tauri://error", () => ok(false));
    });
  }
  return !!window.open(url, `pbb-${token}`, `popup=yes,width=${width},height=${height}`);
}

export async function closeThisWindow() {
  if (isTauri) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().close();
  } else window.close();
}
