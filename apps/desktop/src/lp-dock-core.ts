// Launchpad magnets use a common coordinate space for every screen and window. On Windows that is physical pixels.
import type { Dir } from "./desktop";
import { MIN_H, MIN_W } from "./lpwin-core";
import type { WinRect } from "./windows";

export type LpGesture = "move" | Dir;

const separation = (a: number, b: number, c: number, d: number) => Math.max(0, c - b, a - d);

function overlap(r: WinRect, a: WinRect): number {
  return Math.max(0, Math.min(r.x + r.w, a.x + a.w) - Math.max(r.x, a.x)) *
         Math.max(0, Math.min(r.y + r.h, a.y + a.h) - Math.max(r.y, a.y));
}

/** Snap visible edges. scale converts the moving window's CSS pixels to units in the common space. */
export function snapLpRect(rect: WinRect, peers: readonly WinRect[], areas: readonly WinRect[], gesture: LpGesture,
                           scale = 1, reachCss = 8): WinRect {
  let area: WinRect | undefined, most = 0;
  for (const a of areas) {
    const covered = overlap(rect, a);
    if (covered > most) { area = a; most = covered; }
  }
  if (!area) return rect;

  const moving = gesture === "move", reach = reachCss * scale;
  const axis = (at: "x" | "y", size: "w" | "h", cross: "x" | "y", crossSize: "w" | "h",
                lead: Dir, trail: Dir, minCss: number) => {
    const start = rect[at], end = start + rect[size], minSize = Math.ceil(minCss * scale);
    const lower = area[at], upper = lower + area[size];
    // A window may already straddle the work area. A magnet must never increase an existing overhang.
    const minStart = Math.min(lower, start), maxEnd = Math.max(upper, end);
    const leading = [lower], trailing = [upper];
    for (const peer of peers) {
      const apart = separation(rect[cross], rect[cross] + rect[crossSize], peer[cross], peer[cross] + peer[crossSize]);
      if (apart <= reach) { leading.push(peer[at] + peer[size]); trailing.push(peer[at]); }
      if (apart <= 4 * reach) { leading.push(peer[at]); trailing.push(peer[at] + peer[size]); }
    }

    let best = Infinity, result = [start, rect[size]];
    const tryEdge = (target: number, from: number, left: boolean) => {
      const delta = target - from, distance = Math.abs(delta);
      if (distance > reach || distance >= best) return;
      const a = moving || left ? start + delta : start;
      const z = moving || !left ? end + delta : end;
      if (a < minStart || z > maxEnd || z - a < minSize) return;
      best = distance;
      result = [a, moving ? rect[size] : z - a];
    };
    if (moving || gesture.includes(lead)) for (const target of leading) tryEdge(target, start, true);
    if (moving || gesture.includes(trail)) for (const target of trailing) tryEdge(target, end, false);
    return result;
  };

  const [x, w] = axis("x", "w", "y", "h", "w", "e", MIN_W);
  const [y, h] = axis("y", "h", "x", "w", "n", "s", MIN_H);
  return { x, y, w, h };
}
