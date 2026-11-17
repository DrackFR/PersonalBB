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

// ---- Windows-style snapping (empty zones, dropAt, autoInsert)
import { autoInsert, compact, dropAt, leaf, leaves, prune, split, tidy, validTree } from "../src/tiling.ts";
const W = (t: Tile | null) => (t ? Object.fromEntries([...rects(t)].filter(([k]) => k > 0).map(([k, r]) => [k, [r.x0, r.x1, r.y0, r.y1].map((x) => +x.toFixed(3))])) : {});
const full = (t: Tile | null) => !!t && Math.abs(area(t) - 1) < 1e-9;

ok("snapping a free window to the left edge of an empty desktop: left half, right half stays empty", () => {
  const { tree } = dropAt(null, 7, { zone: "left" });
  assert.deepEqual(W(tree), { 7: [0, 0.5, 0, 1] });
  assert.equal(leaves(tree!).filter((x) => x < 0).length, 1);
  assert.ok(full(tree));
});
ok("the next window snapped to the right edge fills the empty half", () => {
  const a = dropAt(null, 1, { zone: "left" }).tree;
  const b = dropAt(a, 2, { zone: "right" }).tree!;
  assert.deepEqual(W(b), { 1: [0, 0.5, 0, 1], 2: [0.5, 1, 0, 1] });
  assert.equal(leaves(b).filter((x) => x < 0).length, 0);
});
ok("four corners make an exact 2×2 whose middle borders still move in segments", () => {
  let t: Tile | null = null;
  ([[1, "tl"], [2, "tr"], [3, "bl"], [4, "br"]] as const).forEach(([id, zone]) => { t = dropAt(t, id, { zone }).tree; });
  assert.deepEqual(W(t), { 1: [0, 0.5, 0, 0.5], 2: [0.5, 1, 0, 0.5], 3: [0, 0.5, 0.5, 1], 4: [0.5, 1, 0.5, 1] });
  assert.equal(leaves(t!).length, 4);
});
ok("a half over snapped panels pushes the whole layout into the other half (auto-arrange)", () => {
  const t = dropAt(preset("2x2", [1, 2, 3, 4]), 5, { zone: "left" }).tree!;
  assert.deepEqual(W(t)[5], [0, 0.5, 0, 1]);
  assert.deepEqual(W(t)[1], [0.5, 0.75, 0, 0.5]);
  assert.deepEqual(W(t)[4], [0.75, 1, 0.5, 1]);
  assert.ok(full(t));
});
ok("a half over a layout with an empty zone closes the zone first: the panel moves aside instead of shrinking", () => {
  const a = dropAt(null, 1, { zone: "top" }).tree; // 1 on top, bottom empty
  const b = dropAt(a, 2, { zone: "right" }).tree!;
  assert.deepEqual(W(b), { 1: [0, 0.5, 0, 1], 2: [0.5, 1, 0, 1] });
});
ok("a corner over a tall panel splits it so the new one gets exactly the quarter", () => {
  const t = dropAt(split("row", leaf(1), leaf(2)), 3, { zone: "tr" }).tree!;
  assert.deepEqual(W(t), { 1: [0, 0.5, 0, 1], 3: [0.5, 1, 0, 0.5], 2: [0.5, 1, 0.5, 1] });
});
ok("dragging a snapped panel to the other side swaps the halves (its zone goes to the neighbour)", () => {
  const t = dropAt(split("row", leaf(1), leaf(2)), 1, { zone: "right" }).tree!;
  assert.deepEqual(W(t), { 2: [0, 0.5, 0, 1], 1: [0.5, 1, 0, 1] });
});
ok("dragging the only snapped panel to a corner: it takes the quarter, the rest is empty", () => {
  const t = dropAt(leaf(1), 1, { zone: "bl" }).tree!;
  assert.deepEqual(W(t), { 1: [0, 0.5, 0.5, 1] });
  assert.ok(full(t));
});
ok("Shift-drop on a panel's edge places beside it; the old zone is given to the neighbours", () => {
  const t = dropAt(preset("2x2", [1, 2, 3, 4]), 4, { at: 1, side: "left" }).tree!;
  assert.deepEqual(W(t)[4], [0, 0.25, 0, 0.5]);
  assert.deepEqual(W(t)[2], [0.5, 1, 0, 1]);
  assert.ok(full(t));
});
ok("Shift-drop in the middle: two snapped panels swap; a free window takes the place and the panel is evicted", () => {
  const q = preset("2x2", [1, 2, 3, 4]);
  assert.deepEqual(W(dropAt(q, 4, { at: 1, side: "center" }).tree)[4], [0, 0.5, 0, 0.5]);
  const r = dropAt(q, 9, { at: 2, side: "center" });
  assert.equal(r.evicted, 2);
  assert.deepEqual(W(r.tree)[9], [0.5, 1, 0, 0.5]);
  assert.ok(!W(r.tree)[2]);
});
ok("moving a snapped panel into the empty zone beside it leaves its own zone empty (it does not swallow both)", () => {
  const a = dropAt(null, 1, { zone: "left" }).tree!;
  const hole = leaves(a).find((x) => x < 0)!;
  const b = dropAt(a, 1, { at: hole, side: "center" }).tree!;
  assert.deepEqual(W(b), { 1: [0, 0.5, 0, 1].map((x, i) => (i < 2 ? x + 0.5 : x)) });
  assert.ok(full(b));
});
ok("empty zones merge, an all-empty layout is null, compact closes zones and prune drops missing panels", () => {
  assert.equal(tidy(split("row", leaf(-1), split("col", leaf(-2), leaf(-3)))), null);
  assert.deepEqual(W(compact(split("row", leaf(1), leaf(-1)))), { 1: [0, 1, 0, 1] });
  assert.deepEqual(W(prune(preset("2x2", [1, 2, 3, 4]), [1, 2, 4])), { 1: [0, 0.5, 0, 1], 2: [0.5, 1, 0, 0.5], 4: [0.5, 1, 0.5, 1] });
  assert.equal(prune(split("row", leaf(1), leaf(-1)), [2]), null);
});
ok("autoInsert fills the largest empty zone first, else halves the given panel across its longer side", () => {
  const a = dropAt(dropAt(null, 1, { zone: "tl" }).tree, 2, { zone: "tr" }).tree!; // bottom-left and bottom-right empty
  assert.deepEqual(W(autoInsert(a, 3, 1))[3].slice(2), [0.5, 1]);
  assert.deepEqual(W(autoInsert(split("row", leaf(1), leaf(2)), 3, 2, 16 / 9)), { 1: [0, 0.5, 0, 1], 2: [0.5, 1, 0, 0.5], 3: [0.5, 1, 0.5, 1] });
  assert.deepEqual(W(autoInsert(null, 1, null)), { 1: [0, 1, 0, 1] });
});
ok("validTree: a saved tree is checked before use", () => {
  const good = preset("2x2", [1, 2, 3, 4]);
  assert.deepEqual(validTree(JSON.parse(JSON.stringify(good))), good);
  assert.equal(validTree(null), null);
  assert.equal(validTree({ t: "split", dir: "row", r: NaN, a: leaf(1), b: leaf(2) }), null);
  assert.equal(validTree({ t: "split", dir: "diag", r: 0.5, a: leaf(1), b: leaf(2) }), null);
  assert.equal(validTree({ t: "split", dir: "row", r: 0.5, a: leaf(1), b: leaf(1) }), null);
  assert.equal(validTree({ t: "split", dir: "row", r: 0.5, a: leaf(1) }), null);
  assert.equal(validTree({ t: "leaf", id: 1.5 }), null);
  assert.equal((validTree({ t: "split", dir: "col", r: -3, a: leaf(1), b: leaf(-1) }) as any).r, 0.05);
});
console.log(`${n} passed (with snapping)`);
