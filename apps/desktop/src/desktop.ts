// Free-window desktop geometry (pure functions; panels.ts applies them to the DOM). A free window's rectangle is a
// Box: fractions of the desktop (#grid) for its top-left corner and size, so windows keep their proportions when the
// app window is resized. While dragging or resizing, the work is done in pixels (Px, relative to the desktop).
import type { Rect, Zone } from "./tiling";

export interface Box { x: number; y: number; w: number; h: number }
export interface Px { l: number; t: number; w: number; h: number }
/** Resize handle: an edge or a corner (n, s, e, w, ne, nw, se, sw). */
export type Dir = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";

/** Desktop margin and gap between arranged panels, in px (the CSS in panels.ts place() uses the same numbers). 8 px
 *  since 2026-11-11 (the grey desk shows between the panels, user reference 21); 3 px before (OLD_GAP). */
export let GAP = 8;
/** Clássico puts the panels nearly edge to edge, as the terminal's windows (shell/bbterm.ts). */
export function setDeskGap(px: number) { GAP = px; }
/** The gap of earlier versions: panels.ts re-spaces a desk still arranged with it (PanelManager.respace). */
export const OLD_GAP = 3;

const clamp = (v: number, a: number, b: number) => Math.min(Math.max(v, a), Math.max(a, b));

/** Pixel rectangle of a snapped tile (fractional rect of the split tree): a `gap` margin around the desktop and a
 *  `gap` between neighbours, shared by both sides. */
export function tilePx(r: Rect, W: number, H: number, gap = GAP): Px {
  const start = (v: number, L: number) => gap + (L - 2 * gap) * v + (v > 0 ? gap / 2 : 0);
  const size = (a: number, b: number, L: number) => (L - 2 * gap) * (b - a) - (a > 0 ? gap / 2 : 0) - (b < 1 ? gap / 2 : 0);
  return { l: start(r.x0, W), t: start(r.y0, H), w: size(r.x0, r.x1, W), h: size(r.y0, r.y1, H) };
}

export const toBox = (p: Px, W: number, H: number): Box => ({ x: p.l / W, y: p.t / H, w: p.w / W, h: p.h / H });
export const toPx = (b: Box, W: number, H: number): Px => ({ l: b.x * W, t: b.y * H, w: b.w * W, h: b.h * H });
/** A snapped tile as a free-window box (the window stays exactly where it is when snapping is turned off). */
export const tileBox = (r: Rect, W: number, H: number, gap = GAP): Box => toBox(tilePx(r, W, H, gap), W, H);

/** Snap zone under the pointer (px relative to the desktop), Windows-style: the pointer at a side of the desktop
 *  (within `edge` px, or past it — over the top bar or the status bar) snaps to that half; near a corner (the outer
 *  `corner` share of the side) it snaps to the quarter. */
export function zoneAt(px: number, py: number, W: number, H: number, edge = 8): Zone | null {
  const l = px <= edge, r = px >= W - edge, t = py <= edge, b = py >= H - edge;
  if (!l && !r && !t && !b) return null;
  const cx = Math.max(56, W * 0.12), cy = Math.max(56, H * 0.15);
  const nearL = px <= cx, nearR = px >= W - cx, nearT = py <= cy, nearB = py >= H - cy;
  if ((l && nearT) || (t && nearL)) return "tl";
  if ((r && nearT) || (t && nearR)) return "tr";
  if ((l && nearB) || (b && nearL)) return "bl";
  if ((r && nearB) || (b && nearR)) return "br";
  return l ? "left" : r ? "right" : t ? "top" : "bottom";
}

/** Keep a moving window inside the desktop. */
export function clampMove(b: Px, W: number, H: number): Px {
  return { ...b, l: clamp(b.l, 0, W - b.w), t: clamp(b.t, 0, H - b.h) };
}

/** Lines a window side can stick to (lead = left/top side, trail = right/bottom side): the desktop margins; beside a
 *  window (level with it on the other axis) its sides with the gap between, so the two touch; near a window on the
 *  other axis its sides flush, so the two line up. */
function lines(b: Px, others: Px[], W: number, H: number, reach: number) {
  const lead = { x: [GAP], y: [GAP] }, trail = { x: [W - GAP], y: [H - GAP] };
  const dist = (a0: number, a1: number, b0: number, b1: number) => Math.max(0, b0 - a1, a0 - b1);
  for (const o of others) {
    const dx = dist(b.l, b.l + b.w, o.l, o.l + o.w), dy = dist(b.t, b.t + b.h, o.t, o.t + o.h);
    if (dy <= reach) { lead.x.push(o.l + o.w + GAP); trail.x.push(o.l - GAP); }
    if (dy <= 4 * reach) { lead.x.push(o.l); trail.x.push(o.l + o.w); }
    if (dx <= reach) { lead.y.push(o.t + o.h + GAP); trail.y.push(o.t - GAP); }
    if (dx <= 4 * reach) { lead.y.push(o.t); trail.y.push(o.t + o.h); }
  }
  return { lead, trail };
}

const nearest = (v: number, cand: number[], reach: number): number | null => {
  let best: number | null = null, d = reach + 1e-9;
  for (const c of cand) if (Math.abs(c - v) <= d) { d = Math.abs(c - v); best = c; }
  return best;
};

/** Magnetic edges while moving: a side within `reach` px of a line sticks to it (the closer of the two sides wins). */
export function magnetMove(b: Px, others: Px[], W: number, H: number, reach = 8): Px {
  const { lead, trail } = lines(b, others, W, H, reach);
  const axis = (pos: number, size: number, a: number[], z: number[]) => {
    const s = nearest(pos, a, reach), e = nearest(pos + size, z, reach);
    if (s === null && e === null) return pos;
    if (e === null || (s !== null && Math.abs(s - pos) <= Math.abs(e - pos - size))) return s!;
    return e - size;
  };
  return { ...b, l: axis(b.l, b.w, lead.x, trail.x), t: axis(b.t, b.h, lead.y, trail.y) };
}

/** Resize from an edge or corner by (dx, dy), keeping a minimum size and the window inside the desktop. */
export function resizePx(s: Px, dir: Dir, dx: number, dy: number, W: number, H: number, minW: number, minH: number): Px {
  let { l, t, w, h } = s;
  if (dir.includes("e")) w = clamp(s.w + dx, minW, W - s.l);
  if (dir.includes("s")) h = clamp(s.h + dy, minH, H - s.t);
  if (dir.includes("w")) {
    l = clamp(s.l + dx, 0, s.l + s.w - minW);
    w = s.l + s.w - l;
  }
  if (dir.includes("n")) {
    t = clamp(s.t + dy, 0, s.t + s.h - minH);
    h = s.t + s.h - t;
  }
  return { l, t, w, h };
}

/** Magnetic edges while resizing: only the sides being dragged stick (and never below the minimum size). */
export function magnetResize(b: Px, dir: Dir, others: Px[], W: number, H: number, minW: number, minH: number, reach = 8): Px {
  const { lead, trail } = lines(b, others, W, H, reach);
  let { l, t, w, h } = b;
  const r = l + w, bt = t + h;
  if (dir.includes("e")) { const v = nearest(r, trail.x, reach); if (v !== null && v - l >= minW) w = v - l; }
  if (dir.includes("s")) { const v = nearest(bt, trail.y, reach); if (v !== null && v - t >= minH) h = v - t; }
  if (dir.includes("w")) { const v = nearest(l, lead.x, reach); if (v !== null && r - v >= minW) { l = v; w = r - v; } }
  if (dir.includes("n")) { const v = nearest(t, lead.y, reach); if (v !== null && bt - v >= minH) { t = v; h = bt - v; } }
  return { l, t, w, h };
}

/** Snap to grid (Settings → Workspace): a moving window's top-left corner lands on a multiple of `step` px. */
export function gridMove(b: Px, step: number, W: number, H: number): Px {
  if (!(step > 1)) return b;
  const r = (v: number) => Math.round(v / step) * step;
  return clampMove({ ...b, l: r(b.l), t: r(b.t) }, W, H);
}

/** Snap to grid while resizing: only the sides being dragged land on the grid (never below the minimum size, never
 *  outside the desktop). */
export function gridResize(b: Px, dir: Dir, step: number, W: number, H: number, minW: number, minH: number): Px {
  if (!(step > 1)) return b;
  const r = (v: number) => Math.round(v / step) * step;
  let { l, t, w, h } = b;
  const R = l + w, B = t + h;
  if (dir.includes("e")) { const v = Math.min(r(R), W); if (v - l >= minW) w = v - l; }
  if (dir.includes("s")) { const v = Math.min(r(B), H); if (v - t >= minH) h = v - t; }
  if (dir.includes("w")) { const v = Math.max(r(l), 0); if (R - v >= minW) { l = v; w = R - v; } }
  if (dir.includes("n")) { const v = Math.max(r(t), 0); if (B - v >= minH) { t = v; h = B - v; } }
  return { l, t, w, h };
}

const overlap = (a: Box, b: Box) =>
  Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));

/** Total area of `b` covered by the other windows (overlaps among the others are counted twice; good enough). */
export const covered = (b: Box, others: Box[]) => others.reduce((s, o) => s + overlap(b, o), 0);

/** Where a new w×h window overlaps the open windows least (scanning the desktop in steps; ties go top-left). mx, my:
 *  the desktop margin as fractions. */
export function freeSpot(w: number, h: number, others: Box[], mx = 0, my = 0, step = 0.02): Box {
  let best: Box = { x: mx, y: my, w, h }, least = Infinity;
  const xEnd = Math.max(mx, 1 - mx - w), yEnd = Math.max(my, 1 - my - h);
  for (let y = my; y <= yEnd + 1e-9; y += step) {
    for (let x = mx; x <= xEnd + 1e-9; x += step) {
      const c = covered({ x, y, w, h }, others);
      if (c < least - 1e-9) {
        least = c;
        best = { x, y, w, h };
      }
    }
  }
  return best;
}

/** Cascade: windows of one size, each offset down and right from the previous one, starting over at the top-left
 *  when the next would leave the desktop. */
export function cascade(n: number, W: number, H: number, w = 0.55, h = 0.6, step = 28): Box[] {
  const out: Box[] = [];
  const sx = step / W, sy = step / H, mx = GAP / W, my = GAP / H;
  let x = mx, y = my;
  for (let i = 0; i < n; i++) {
    if (x + w > 1 - mx + 1e-9 || y + h > 1 - my + 1e-9) {
      x = mx;
      y = my;
    }
    out.push({ x, y, w, h });
    x += sx;
    y += sy;
  }
  return out;
}

// ---- saved-layout sanity (2026-11-17): a layout computed while the desk had no size (a hidden or 0×0 browser
// preview: tilePx on an 8×8 px desk gives x:1, y:1, w:-1, h:-1 for every 2×2 tile) put every window off-screen, and the
// boxes were saved and restored as they were. Geometry is now computed only against a usable desk size (deskSize) and
// every restored box goes through sanitizeBox / repairBoxes.

/** Smallest desk (px, each side) geometry may be computed against: below it the GAP margins eat the panels. */
export const MIN_DESK = 2 * GAP + 160;
/** Smallest share of the desk a restored window may have on each side, and must show on screen. */
export const MIN_FRAC = 0.03;

/** The desk size to compute geometry with: the measured one when usable, else the window's, else a nominal
 *  1280×800 (`ok` false then: the result is an estimate, nothing measured should be trusted or saved from it). */
export function deskSize(w: number, h: number, winW = 0, winH = 0): { W: number; H: number; ok: boolean } {
  const good = (v: number) => Number.isFinite(v) && v >= MIN_DESK;
  return { W: good(w) ? w : good(winW) ? winW : 1280, H: good(h) ? h : good(winH) ? winH : 800, ok: good(w) && good(h) };
}

/** A restored free-window box made safe: null when it cannot be used (not an object, a non-finite number, a side
 *  below `min`, or less than `min` of it on the desk on either axis); otherwise the box no larger than the desk and
 *  moved inside it. */
export function sanitizeBox(b: unknown, min = MIN_FRAC): Box | null {
  if (!b || typeof b !== "object") return null;
  const { x, y, w, h } = b as Record<string, unknown>;
  const v = [x, y, w, h];
  if (!v.every((n) => typeof n === "number" && Number.isFinite(n))) return null;
  const [bx, by, bw, bh] = v as number[];
  if (bw < min || bh < min) return null;
  const shown = (a: number, len: number) => Math.min(1, a + len) - Math.max(0, a);
  if (shown(bx, bw) < min || shown(by, bh) < min) return null;
  const W = Math.min(bw, 1), H = Math.min(bh, 1);
  return { x: clamp(bx, 0, 1 - W), y: clamp(by, 0, 1 - H), w: W, h: H };
}

/** Sanitise every restored box; the unusable ones take their default (the layout preset's place for that panel).
 *  `bad`: indexes that fell back. */
export function repairBoxes(list: unknown[], defaults: Box[], min = MIN_FRAC): { boxes: Box[]; bad: number[] } {
  const bad: number[] = [];
  const boxes = list.map((b, i) => {
    const s = sanitizeBox(b, min);
    if (s) return s;
    bad.push(i);
    return { ...defaults[i] };
  });
  return { boxes, bad };
}

/** Whether any window shows on the desk: at least `min` px of it on both axes (px rectangles relative to the desk). */
export function anyVisible(list: Px[], W: number, H: number, min = 24): boolean {
  return list.some((p) => Math.min(W, p.l + p.w) - Math.max(0, p.l) >= min && Math.min(H, p.t + p.h) - Math.max(0, p.t) >= min);
}
