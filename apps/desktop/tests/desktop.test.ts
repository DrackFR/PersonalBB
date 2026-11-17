// Free-window geometry: snap zones, magnetic edges, resize limits, placement. Run: pnpm test.
import assert from "node:assert/strict";
import { GAP, MIN_DESK, anyVisible, cascade, clampMove, deskSize, repairBoxes, sanitizeBox, freeSpot, magnetMove, magnetResize, resizePx, tileBox, tilePx, zoneAt } from "../src/desktop.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const W = 1600, H = 900;

ok("tiles keep a 3 px margin and a 3 px gap shared by both neighbours", () => {
  const a = tilePx({ x0: 0, x1: 0.5, y0: 0, y1: 1 }, W, H), b = tilePx({ x0: 0.5, x1: 1, y0: 0, y1: 1 }, W, H);
  assert.equal(a.l, GAP);
  assert.equal(b.l - (a.l + a.w), GAP);
  assert.equal(b.l + b.w, W - GAP);
  assert.equal(a.t, GAP);
  assert.equal(a.h, H - 2 * GAP);
  const box = tileBox({ x0: 0.5, x1: 1, y0: 0, y1: 1 }, W, H);
  assert.ok(Math.abs(box.x * W - b.l) < 1e-9);
});
ok("snap zones: the sides give halves, near a corner a quarter, past the edge still counts, the middle nothing", () => {
  assert.equal(zoneAt(2, 450, W, H), "left");
  assert.equal(zoneAt(W - 1, 450, W, H), "right");
  assert.equal(zoneAt(800, -30, W, H), "top");
  assert.equal(zoneAt(800, H + 5, W, H), "bottom");
  assert.equal(zoneAt(3, 40, W, H), "tl");
  assert.equal(zoneAt(1500, 0, W, H), "tr");
  assert.equal(zoneAt(0, 880, W, H), "bl");
  assert.equal(zoneAt(W, H, W, H), "br");
  assert.equal(zoneAt(40, 450, W, H), null);
  assert.equal(zoneAt(800, 450, W, H), null);
});
ok("a moving window stays inside the desktop", () => {
  assert.deepEqual(clampMove({ l: -50, t: 2000, w: 400, h: 300 }, W, H), { l: 0, t: 600, w: 400, h: 300 });
});
ok("magnetic edges: touch a neighbour with the gap, line up flush, stick to the desktop margin; far away nothing", () => {
  const other = { l: 100, t: 100, w: 400, h: 300 };
  assert.equal(magnetMove({ l: 506, t: 120, w: 300, h: 200 }, [other], W, H).l, 500 + GAP);
  assert.equal(magnetMove({ l: 503, t: 106, w: 300, h: 200 }, [other], W, H).t, 100);
  assert.equal(magnetMove({ l: 506, t: 120, w: 300, h: 200 }, [other], W, H).t, 120);
  assert.equal(magnetMove({ l: 7, t: 600, w: 300, h: 200 }, [], W, H).l, GAP);
  assert.equal(magnetMove({ l: 900, t: 600, w: 300, h: 200 }, [other], W, H).l, 900);
  // a window far below does not pull the side (not level with it)
  assert.equal(magnetMove({ l: 506, t: 700, w: 300, h: 150 }, [other], W, H).l, 506);
});
ok("resizing from the left/top edges moves that side only and keeps the minimum size", () => {
  const s = { l: 200, t: 200, w: 400, h: 300 };
  assert.deepEqual(resizePx(s, "w", -50, 0, W, H, 220, 120), { l: 150, t: 200, w: 450, h: 300 });
  assert.deepEqual(resizePx(s, "nw", 500, 500, W, H, 220, 120), { l: 380, t: 380, w: 220, h: 120 });
  assert.deepEqual(resizePx(s, "se", 5000, 5000, W, H, 220, 120), { l: 200, t: 200, w: W - 200, h: H - 200 });
  assert.deepEqual(resizePx(s, "n", 0, -500, W, H, 220, 120), { l: 200, t: 0, w: 400, h: 500 });
});
ok("magnetic resize sticks only the dragged side", () => {
  const other = { l: 700, t: 200, w: 300, h: 300 };
  const b = magnetResize({ l: 200, t: 200, w: 494, h: 300 }, "e", [other], W, H, 220, 120);
  assert.equal(b.l, 200);
  assert.equal(b.l + b.w, 700 - GAP);
});
ok("a new window goes where it covers the others least (an empty desktop: top-left)", () => {
  const m = GAP / W;
  assert.deepEqual(freeSpot(0.4, 0.5, [], m, GAP / H), { x: m, y: GAP / H, w: 0.4, h: 0.5 });
  const spot = freeSpot(0.4, 0.5, [{ x: 0, y: 0, w: 0.5, h: 1 }], m, GAP / H);
  assert.ok(spot.x >= 0.5 - 1e-9);
});
ok("cascade steps down-right and starts over at the top-left before leaving the desktop", () => {
  const c = cascade(30, W, H, 0.55, 0.6);
  assert.ok(c.every((b) => b.x + b.w <= 1 + 1e-9 && b.y + b.h <= 1 + 1e-9));
  assert.ok(c[1].x > c[0].x && c[1].y > c[0].y);
  assert.ok(c.some((b, i) => i > 0 && b.x === c[0].x));
});
ok("root cause of the off-screen layout: a 2x2 tile on an 8x8 px desk is x:1, y:1, w:-1, h:-1", () => {
  for (const r of [{ x0: 0, x1: 0.5, y0: 0, y1: 0.5 }, { x0: 0.5, x1: 1, y0: 0.5, y1: 1 }]) {
    assert.deepEqual(tileBox(r, 8, 8), { x: 1, y: 1, w: -1, h: -1 });
  }
});
ok("deskSize: a hidden or collapsed desk is never measured; the window size or a nominal one stands in", () => {
  assert.deepEqual(deskSize(1600, 900), { W: 1600, H: 900, ok: true });
  assert.deepEqual(deskSize(8, 8, 1400, 850), { W: 1400, H: 850, ok: false });
  assert.deepEqual(deskSize(0, 0, 0, 0), { W: 1280, H: 800, ok: false });
  assert.deepEqual(deskSize(NaN, 900, 1000, 700), { W: 1000, H: 900, ok: false });
  assert.equal(deskSize(MIN_DESK - 1, 900).ok, false);
  // a 2x2 tile computed on the stand-in size is a sane box
  const { W: w, H: h } = deskSize(8, 8, 0, 0);
  assert.ok(sanitizeBox(tileBox({ x0: 0.5, x1: 1, y0: 0.5, y1: 1 }, w, h)));
});
ok("sanitizeBox rejects non-finite, negative, too small and off-screen boxes", () => {
  assert.equal(sanitizeBox({ x: 1, y: 1, w: -1, h: -1 }), null);
  assert.equal(sanitizeBox({ x: 0.1, y: 0.1, w: 0, h: 0.5 }), null);
  assert.equal(sanitizeBox({ x: 0.1, y: 0.1, w: 0.01, h: 0.5 }), null);
  assert.equal(sanitizeBox({ x: NaN, y: 0, w: 0.5, h: 0.5 }), null);
  assert.equal(sanitizeBox({ x: 0, y: 0, w: Infinity, h: 0.5 }), null);
  assert.equal(sanitizeBox({ x: "0", y: 0, w: 0.5, h: 0.5 }), null);
  assert.equal(sanitizeBox(null), null);
  assert.equal(sanitizeBox(undefined), null);
  assert.equal(sanitizeBox({ x: 1, y: 0.2, w: 0.4, h: 0.4 }), null);      // starts at the right edge
  assert.equal(sanitizeBox({ x: -0.6, y: 0.2, w: 0.5, h: 0.4 }), null);   // wholly left of the desk
  assert.equal(sanitizeBox({ x: 0.2, y: 2, w: 0.5, h: 0.4 }), null);      // below it
});
ok("sanitizeBox keeps a good box and clamps a partly off-screen or oversized one inside the desk", () => {
  assert.deepEqual(sanitizeBox({ x: 0.1, y: 0.2, w: 0.3, h: 0.4 }), { x: 0.1, y: 0.2, w: 0.3, h: 0.4 });
  assert.deepEqual(sanitizeBox({ x: 0.8, y: -0.1, w: 0.4, h: 0.5 }), { x: 0.6, y: 0, w: 0.4, h: 0.5 });
  assert.deepEqual(sanitizeBox({ x: -0.2, y: 0, w: 1.5, h: 1.2 }), { x: 0, y: 0, w: 1, h: 1 });
});
ok("repairBoxes: bad boxes take their default (the preset tile), good ones stay", () => {
  const defs = [{ x: 0, y: 0, w: 0.5, h: 0.5 }, { x: 0.5, y: 0, w: 0.5, h: 0.5 }, { x: 0, y: 0.5, w: 0.5, h: 0.5 }];
  const { boxes, bad } = repairBoxes([{ x: 1, y: 1, w: -1, h: -1 }, { x: 0.2, y: 0.2, w: 0.3, h: 0.3 }, { x: 0, y: 0, w: NaN, h: 1 }], defs);
  assert.deepEqual(bad, [0, 2]);
  assert.deepEqual(boxes, [defs[0], { x: 0.2, y: 0.2, w: 0.3, h: 0.3 }, defs[2]]);
  assert.notEqual(boxes[0], defs[0]); // a copy, not the default object itself
  const all = repairBoxes(Array(4).fill({ x: 1, y: 1, w: -1, h: -1 }), Array(4).fill(defs[0]));
  assert.deepEqual(all.bad, [0, 1, 2, 3]);
});
ok("anyVisible: windows 2 px wide in the corner do not count as shown", () => {
  const corner = Array(4).fill({ l: 1598, t: 898, w: 2, h: 2 });
  assert.equal(anyVisible(corner, W, H), false);
  assert.equal(anyVisible([{ l: -500, t: 0, w: 400, h: 300 }], W, H), false);
  assert.equal(anyVisible([...corner, { l: 1500, t: 800, w: 400, h: 300 }], W, H), true);
  assert.equal(anyVisible([], W, H), false);
});
console.log(`${n} passed`);
