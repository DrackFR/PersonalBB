// Split-tree layout: close / add / resize cases. Run: pnpm test (Node strips the TypeScript types).
import assert from "node:assert/strict";
import { ids, insert, preset, rects, reconcile, remove, transpose, type Rect, type Tile } from "../src/tiling.ts";

const R = (t: Tile) => Object.fromEntries([...rects(t)].map(([k, r]) => [k, [r.x0, r.x1, r.y0, r.y1].map((x) => +x.toFixed(3))]));
const area = (t: Tile) => [...rects(t).values()].reduce((s, r: Rect) => s + (r.x1 - r.x0) * (r.y1 - r.y0), 0);
let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };

// 2x2 = row(col(1,3), col(2,4))
const q = preset("2x2", [1, 2, 3, 4]);
ok("2x2 places 1 top-left, 2 top-right, 3 bottom-left, 4 bottom-right", () => {
  assert.deepEqual(R(q), { 1: [0, 0.5, 0, 0.5], 2: [0.5, 1, 0, 0.5], 3: [0, 0.5, 0.5, 1], 4: [0.5, 1, 0.5, 1] });
});
ok("closing 3 lets 1 (above) stretch down; 2 and 4 unchanged", () => {
  const t = remove(q, 3)!;
  assert.deepEqual(R(t), { 1: [0, 0.5, 0, 1], 2: [0.5, 1, 0, 0.5], 4: [0.5, 1, 0.5, 1] });
});
ok("closing 1 lets 3 (below) stretch up", () => {
  assert.deepEqual(R(remove(q, 1)!)[3], [0, 0.5, 0, 1]);
});
ok("rows-first 2x2 (after a bottom-row drag) still fills 3 from above when rows are aligned", () => {
  const rowsFirst = transpose(q); // col(row(1,2), row(3,4))
  assert.deepEqual(R(remove(rowsFirst, 3)!)[1], [0, 0.5, 0, 1]);
});
ok("rows-first with offset bottom border: 4 fills 3's space from the side (no overlap)", () => {
  const t: Tile = { t: "split", dir: "col", r: 0.5, a: { t: "split", dir: "row", r: 0.5, a: { t: "leaf", id: 1 }, b: { t: "leaf", id: 2 } },
                    b: { t: "split", dir: "row", r: 0.7, a: { t: "leaf", id: 3 }, b: { t: "leaf", id: 4 } } };
  const out = remove(t, 3)!;
  assert.deepEqual(R(out)[4], [0, 1, 0.5, 1]);
  assert.deepEqual(R(out)[1], [0, 0.5, 0, 0.5]);
  assert.ok(Math.abs(area(out) - 1) < 1e-9);
});
ok("transposing an offset 2x2 straightens the other axis and keeps full coverage", () => {
  const t: Tile = { t: "split", dir: "row", r: 0.6, a: { t: "split", dir: "col", r: 0.3, a: { t: "leaf", id: 1 }, b: { t: "leaf", id: 3 } },
                    b: { t: "split", dir: "col", r: 0.7, a: { t: "leaf", id: 2 }, b: { t: "leaf", id: 4 } } };
  const u = transpose(t);
  assert.deepEqual(R(u)[1], [0, 0.6, 0, 0.5]);
  assert.deepEqual(R(u)[4], [0.6, 1, 0.5, 1]);
  assert.ok(Math.abs(area(u) - 1) < 1e-9);
});
ok("adding a panel halves only the target panel", () => {
  const t = insert(q, 4, 5, "row");
  assert.deepEqual(R(t)[4], [0.5, 0.75, 0.5, 1]);
  assert.deepEqual(R(t)[5], [0.75, 1, 0.5, 1]);
  assert.deepEqual(R(t)[1], [0, 0.5, 0, 0.5]);
});
ok("close then add then close keeps full coverage and no duplicates", () => {
  let t = remove(q, 3)!;
  t = insert(t, 1, 5, "col");
  t = remove(t, 2)!;
  assert.deepEqual(ids(t).sort(), [1, 4, 5]);
  assert.ok(Math.abs(area(t) - 1) < 1e-9);
});
ok("closing down to one panel leaves a single full-screen leaf", () => {
  let t: Tile | null = q;
  for (const id of [1, 2, 3]) t = remove(t!, id);
  assert.deepEqual(R(t!), { 4: [0, 1, 0, 1] });
});
ok("auto grid for 5 panels: 3 on top, 2 below, each row equal", () => {
  const t = preset("auto", [1, 2, 3, 4, 5]);
  const r = R(t);
  assert.deepEqual(r[1].map((x) => +x.toFixed(2)), [0, 0.33, 0, 0.5]);
  assert.deepEqual(r[5].map((x) => +x.toFixed(2)), [0.5, 1, 0.5, 1]);
});
ok("1+2 and 3 presets", () => {
  assert.deepEqual(R(preset("1p2", [1, 2, 3]))[1], [0, 0.565, 0, 1]);
  assert.deepEqual(R(preset("3x1", [1, 2, 3]))[2].map((x) => +x.toFixed(2)), [0.33, 0.67, 0, 1]);
});
ok("reconcile drops unknown ids and adds missing ones", () => {
  const t = reconcile(q, [1, 2, 4, 7])!;
  assert.deepEqual(ids(t).sort((a, b) => a - b), [1, 2, 4, 7]);
  assert.ok(Math.abs(area(t) - 1) < 1e-9);
});
console.log(`${n} passed`);

// ---- drag and drop
import { moveTo, swap } from "../src/tiling.ts";
ok("dropping 4 in the middle of 1 swaps their places", () => {
  const t = swap(q, 4, 1);
  assert.deepEqual(R(t)[4], [0, 0.5, 0, 0.5]);
  assert.deepEqual(R(t)[1], [0.5, 1, 0.5, 1]);
});
ok("dropping 4 on the left edge of 1: 4 takes 1's left half, 2 fills 4's old place", () => {
  const t = moveTo(q, 4, 1, "left");
  assert.deepEqual(R(t)[4], [0, 0.25, 0, 0.5]);
  assert.deepEqual(R(t)[1], [0.25, 0.5, 0, 0.5]);
  assert.deepEqual(R(t)[2], [0.5, 1, 0, 1]);
  assert.ok(Math.abs(area(t) - 1) < 1e-9);
});
ok("dropping 3 on the bottom edge of 2 stacks it under 2; 1 fills the left column", () => {
  const t = moveTo(q, 3, 2, "bottom");
  assert.deepEqual(R(t)[1], [0, 0.5, 0, 1]);
  assert.deepEqual(R(t)[2], [0.5, 1, 0, 0.25]);
  assert.deepEqual(R(t)[3], [0.5, 1, 0.25, 0.5]);
  assert.deepEqual(ids(t).sort(), [1, 2, 3, 4]);
});
ok("dropping a panel on itself changes nothing", () => {
  assert.deepEqual(R(moveTo(q, 2, 2, "left")), R(q));
});
console.log(`${n} passed (with drag and drop)`);
