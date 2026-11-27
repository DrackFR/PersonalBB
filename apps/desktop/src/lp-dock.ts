// Launchpad component geometry and native docking. The Launcher supplies visible rectangles from its open page.
import { isTauri } from "./api";
import { snapLpRect, type LpGesture } from "./lp-dock-core";
import { sameRect } from "./lpwin-core";
import { browserComponentFrame, browserComponentRect, channel, moveThisWindow, post, type ComponentGeometry, type Frame, type WinMsg, type WinRect } from "./windows";

let border = { l: 0, t: 0 };
let component: WinRect | null = null;
let geometry: ComponentGeometry | undefined;
let placementPending = false, placing = 0;
let placementChanged: (() => void) | undefined;
let placementQueue = Promise.resolve();

/** A component's rect: the corner of the window and the size of its inside — what opening and moving one set. */
export const componentRect = (): WinRect => component ?? browserComponentRect();
const componentFrame = (): Frame => isTauri ? { ...border, w: 0, h: 0 } : browserComponentFrame();

export function reportComponent(token: string) {
  if (!placementPending) post({ type: "alive", token, rect: componentRect(), frame: componentFrame(), geometry });
}

function dockPeers(token: string, id: number): Promise<WinRect[]> {
  if (!channel) return Promise.resolve([]);
  const bus = channel;
  return new Promise((resolve) => {
    const done = (rects: WinRect[]) => {
      clearTimeout(timer);
      bus.removeEventListener("message", receive);
      resolve(rects);
    };
    const receive = ({ data }: MessageEvent<WinMsg>) => {
      if (data.type === "lp-dock-peers" && data.token === token && data.id === id && data.rects) done(data.rects);
    };
    const timer = setTimeout(() => done([]), 180);
    bus.addEventListener("message", receive);
    post({ type: "lp-dock-peers", token, id });
  });
}

type NativeDrag = LpGesture | "bypass";

/** A component reports its settled geometry. Only Windows' native interaction-end event can trigger docking. */
export async function trackComponent(token: string, canSnap: () => boolean) {
  if (!isTauri) return;
  const { currentMonitor, getCurrentWindow, PhysicalPosition, PhysicalSize } = await import("@tauri-apps/api/window");
  const w = getCurrentWindow();
  const look = async () => {
    const [minimized, maximized] = await Promise.all([w.isMinimized(), w.isMaximized()]);
    if (minimized || maximized) return null;
    const [o, i, size, scale] = await Promise.all([w.outerPosition(), w.innerPosition(), w.innerSize(), w.scaleFactor()]);
    const physical = { x: o.x, y: o.y, w: size.width, h: size.height };
    return { scale, physical, visible: { ...physical, x: i.x, y: i.y } };
  };

  let timer = 0, version = 0, dragging = false, settling = false, checkAgain = false;
  let gesture: NativeDrag | undefined;
  const settle = async () => {
    const id = version, kind = gesture;
    gesture = undefined;
    settling = true;
    checkAgain = false;
    const current = () => id === version && !dragging && !placing;
    try {
      let here = await look();
      if (!current()) return;
      const changed = !!(kind && here && (!geometry || !sameRect(here.physical, geometry.physical, 0)));
      if (changed && here && kind && kind !== "bypass" && canSnap()) {
        try {
          const [monitor, peers] = await Promise.all([currentMonitor(), dockPeers(token, id)]);
          const check = await look();
          if (current() && canSnap() && monitor && check && sameRect(here.visible, check.visible, 0)) {
            const { position, size } = monitor.workArea;
            const area = { x: position.x, y: position.y, w: size.width, h: size.height };
            const to = snapLpRect(here.visible, peers, [area], kind, here.scale);
            const before = here.visible;
            if (to.x !== before.x || to.y !== before.y) {
              await w.setPosition(new PhysicalPosition(here.physical.x + to.x - before.x, here.physical.y + to.y - before.y));
            }
            if (current() && (to.w !== before.w || to.h !== before.h)) await w.setSize(new PhysicalSize(to.w, to.h));
          }
        } catch (e) {
          console.warn("Launchpad docking:", e);
        }
        if (!current()) return;
        here = await look();
      }
      if (!current()) return;
      geometry = here ?? undefined;
      if (here) {
        const { physical: { x, y, w, h }, visible, scale } = here;
        border = { l: (visible.x - x) / scale, t: (visible.y - y) / scale };
        component = { x: x / scale, y: y / scale, w: w / scale, h: h / scale };
      }
      const change = placementPending ? "placement" : changed ? "gesture" : undefined;
      placementPending = false;
      post({ type: "alive", token, rect: componentRect(), frame: componentFrame(), geometry, change });
    } finally {
      settling = false;
      if (version !== id || checkAgain) later();
    }
  };
  const later = () => {
    clearTimeout(timer);
    if (settling) { checkAgain = true; return; }
    if (!dragging && !placing) timer = window.setTimeout(() => void settle().catch((e) => {
      placementPending = false;
      console.warn("component window:", e);
    }), 150);
  };
  placementChanged = () => {
    version++;
    gesture = undefined;
    later();
  };
  channel?.addEventListener("message", ({ data }: MessageEvent<WinMsg>) => {
    if ((data.type === "minimize" || data.type === "close") && data.token === token) {
      version++;
      gesture = undefined;
      later();
    }
  });
  await Promise.all([
    w.onMoved(later), w.onResized(later), w.onScaleChanged(later),
    w.listen<NativeDrag | "begin" | "cancel">("lp-native-drag", ({ payload }) => {
      if (payload === "begin") {
        version++;
        dragging = true;
        gesture = undefined;
      } else {
        dragging = false;
        gesture = payload === "cancel" ? undefined : payload;
      }
      later();
    }),
  ]);
  later();
}

/** A Launcher placement invalidates pending docking and publishes only the final native geometry. */
export async function placeComponent(rect: WinRect, physical?: WinRect) {
  const changed = placementChanged;
  if (!changed) return moveThisWindow(rect, physical);
  placementPending = true;
  placing++;
  changed();
  try {
    const next = placementQueue.then(() => moveThisWindow(rect, physical));
    placementQueue = next.catch(() => {});
    await next;
  } finally {
    placing--;
    changed();
  }
}
