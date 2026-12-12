// Opens PBQuant pages in a window of their own (docs/pbquant.md: the shell is served by the Jupyter server at
// http://127.0.0.1:<port>/pbquant/…). Always a top-level window, never an iframe: the app's CSP `frame-src` does not allow
// it and the Jupyter login cookie is not sent in a cross-site frame.
//  * Tauri app: a WebviewWindow labelled pbq-main / pbq-help / pbq-examples / pbq-project-… / pbq-app-… (pbq-core.ts windowLabel). The
//    page is remote content: no capability lists these labels (capabilities/default.json names main, panel-*, launcher,
//    settings only), so it has no Tauri IPC. A window that is already open is focused, never navigated (it may hold
//    unsaved work) — unless it belongs to a server run that has ended, which is closed and opened again.
//  * Browser (a Vite dev tab): window.open with a name per label and no opener. The window is reserved inside the click,
//    before the server starts (a start can take a minute and browsers forget the click by then); when the browser
//    refuses it, the caller gets `again()`: a button's click opens it.
// The URL of /api/pbq/open carries the login token: it is passed on, never logged, shown or stored.
import { isTauri, api, post } from "./api";
import { t } from "./format";
import { load, save } from "./state";
import {
  type OpenSpec, type PbqStatus, isPbqLabel, openBody, serverStamp, windowIsCurrent, windowLabel, windowSize, windowTitle,
} from "./pbq-core";

export type OpenResult =
  | { state: "opened" }
  /** The window was open already and came to the front. */
  | { state: "focused" }
  /** The browser blocked the pop-up: call `again()` from a click; false when it is blocked still. */
  | { state: "blocked"; again: () => boolean };

/** Window label -> server run it was opened for (serverStamp). Not secret; shared by this origin's windows. */
const STAMPS_KEY = "pbb.pbq.windows";
const stamps = (): Record<string, string> => load<Record<string, string>>(STAMPS_KEY, {});
const remember = (label: string, stamp: string | null) => {
  const all = stamps();
  if (stamp) all[label] = stamp;
  else delete all[label];
  save(STAMPS_KEY, all);
};

// Opening is serialised per label, so a double click starts one window.
const busy = new Set<string>();
export const isOpening = (spec: OpenSpec): boolean => busy.has(windowLabel(spec));

/** Open (or focus) the window of `spec`. Rejects with the worker's error (ApiError: 424 pack missing, 500 with the
 *  server's log tail) or, in the app, when the window cannot be created.
 *  Call it straight from the click handler: the browser path reserves its window before the first await. */
export async function openPbq(spec: OpenSpec, lang: string, theme: string): Promise<OpenResult> {
  const label = windowLabel(spec);
  if (busy.has(label)) return { state: "focused" };
  busy.add(label);
  // browser: reserve now (synchronously, inside the click); an open window with this name is returned, a new one is blank
  const reserved = isTauri ? null : reserve(label);
  try {
    const status = await api<PbqStatus>("/api/pbq/status").catch(() => null);
    const current = serverStamp(status?.server);
    const live = windowIsCurrent(stamps()[label], current);
    if (isTauri) {
      const found = await tauriWindow(label);
      if (found && live) {
        await focusTauri(found);
        return { state: "focused" };
      }
      if (found) await found.close().catch(() => {}); // a window of an ended server run: its page is dead
    } else if (reserved?.loaded) {
      if (live) {
        reserved.win.focus();
        return { state: "focused" };
      }
    }
    const { url } = await post<{ url: string }>("/api/pbq/open", openBody(spec, lang, theme), {}, { timeoutMs: 300_000 });
    // the run this URL belongs to (the status above may predate the start)
    const after = serverStamp((await api<PbqStatus>("/api/pbq/status").catch(() => null))?.server) ?? current;
    if (isTauri) {
      if (!(await createTauri(label, url, spec))) throw new Error("window");
    } else if (reserved?.win) {
      go(reserved.win, url);
    } else {
      return { state: "blocked", again: () => { const w = window.open("", label); if (!w) return false; go(w, url); remember(label, after); return true; } };
    }
    remember(label, after);
    return { state: "opened" };
  } catch (e) {
    if (reserved && !reserved.loaded) try { reserved.win.close(); } catch { /* already gone */ }
    throw e;
  } finally {
    busy.delete(label);
  }
}

// ---------------------------------------------------------------------------------------------------- browser
function reserve(label: string): { win: Window; loaded: boolean } | null {
  const win = window.open("", label);
  if (!win) return null;
  let blank = false;
  try { blank = win.location.href === "about:blank"; } catch { blank = false; } // another origin: it holds a page already
  if (blank) try {
    win.document.title = "PBQuant Desktop";
    win.document.body.style.cssText = "margin:0;display:grid;place-items:center;height:100vh;background:#111;color:#bbb;font:14px system-ui,sans-serif";
    win.document.body.textContent = t("Iniciando o PBQuant Desktop…", "Starting PBQuant Desktop…");
  } catch { /* not ours to draw on */ }
  return { win, loaded: !blank };
}

function go(win: Window, url: string) {
  try { win.opener = null; } catch { /* already cleared */ }
  win.location.replace(url);
  win.focus();
}

// ---------------------------------------------------------------------------------------------------- Tauri
type Win = import("@tauri-apps/api/webviewWindow").WebviewWindow;

async function tauriWindow(label: string): Promise<Win | null> {
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  return (await WebviewWindow.getByLabel(label)) ?? null;
}

async function focusTauri(w: Win) {
  await w.show().catch(() => {});
  await w.unminimize().catch(() => {});
  await w.setFocus().catch(() => {});
}

async function createTauri(label: string, url: string, spec: OpenSpec): Promise<boolean> {
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  const make = () => new Promise<boolean>((ok) => {
    const win = new WebviewWindow(label, { url, title: windowTitle(spec), ...windowSize(spec), dragDropEnabled: false, center: true, decorations: true, resizable: true });
    void win.once("tauri://created", () => ok(true));
    void win.once("tauri://error", () => ok(false));
  });
  if (await make()) return true;
  await new Promise((r) => setTimeout(r, 600)); // a window with this label may still be closing
  return make();
}

/** Close every PBQuant window of the app (after Stop: their pages belong to a server that is gone). */
export async function closePbqWindows(): Promise<void> {
  save(STAMPS_KEY, {});
  if (!isTauri) return;
  const { WebviewWindow } = await import("@tauri-apps/api/webviewWindow");
  for (const w of await WebviewWindow.getAll()) if (isPbqLabel(w.label)) await w.close().catch(() => {});
}
