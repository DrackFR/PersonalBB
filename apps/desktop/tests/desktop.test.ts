// Free-window geometry: snap zones, magnetic edges, resize limits, placement. Run: pnpm test.
import assert from "node:assert/strict";
import { GAP, cascade, clampMove, freeSpot, magnetMove, magnetResize, resizePx, tileBox, tilePx, zoneAt } from "../src/desktop.ts";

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
console.log(`${n} passed`);
