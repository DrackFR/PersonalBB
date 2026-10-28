// Tiling layout: panels are leaves of a split tree. A split puts two children side by side ("row",
// vertical border) or stacked ("col", horizontal border) at a ratio. Moving a border only resizes the two
// sides of that split; closing a panel lets its neighbour take the space; adding one halves the active panel.

export type Tile = { t: "leaf"; id: number } | { t: "split"; dir: "row" | "col"; r: number; a: Tile; b: Tile };
export interface Rect { x0: number; x1: number; y0: number; y1: number }

export const leaf = (id: number): Tile => ({ t: "leaf", id });
export const split = (dir: "row" | "col", a: Tile, b: Tile, r = 0.5): Tile => ({ t: "split", dir, r, a, b });

export function ids(t: Tile): number[] {
  return t.t === "leaf" ? [t.id] : [...ids(t.a), ...ids(t.b)];
}

/** Fractional rectangle of every panel. */
export function rects(t: Tile, box: Rect = { x0: 0, x1: 1, y0: 0, y1: 1 }, out = new Map<number, Rect>()): Map<number, Rect> {
  if (t.t === "leaf") return out.set(t.id, box);
  const [a, b] = halves(t, box);
  rects(t.a, a, out);
  rects(t.b, b, out);
  return out;
}

export function halves(t: Tile & { t: "split" }, box: Rect): [Rect, Rect] {
  if (t.dir === "row") {
    const x = box.x0 + (box.x1 - box.x0) * t.r;
    return [{ ...box, x1: x }, { ...box, x0: x }];
  }
  const y = box.y0 + (box.y1 - box.y0) * t.r;
  return [{ ...box, y1: y }, { ...box, y0: y }];
}

/** Two perpendicular child splits under one split: the 2×2 pattern whose border can move in segments. */
export function isQuad(t: Tile): t is Tile & { t: "split"; a: Tile & { t: "split" }; b: Tile & { t: "split" } } {
  return t.t === "split" && t.a.t === "split" && t.b.t === "split" && t.a.dir !== t.dir && t.b.dir === t.a.dir;
}

/** row(col(A,C,r1), col(B,D,r2), x) ⇄ col(row(A,B,x), row(C,D,x), avg(r1,r2)) — same panels, other axis first.
 *  If r1 ≠ r2 the result straightens them (four rectangles cannot keep both axes offset). */
export function transpose(t: Tile): Tile {
  if (!isQuad(t)) return t;
  const { a, b } = t;
  const other = t.dir === "row" ? "col" : "row";
  const r = (a.r + b.r) / 2;
  return { t: "split", dir: other, r, a: split(t.dir, a.a, b.a, t.r), b: split(t.dir, a.b, b.b, t.r) };
}

/** Split the panel `at` in two; the new panel takes the second half. */
export function insert(t: Tile, at: number, id: number, dir: "row" | "col"): Tile {
  if (t.t === "leaf") return t.id === at ? split(dir, t, leaf(id)) : t;
  return { ...t, a: insert(t.a, at, id, dir), b: insert(t.b, at, id, dir) };
}

/** Remove a panel; its sibling takes the space. When the panel sits beside its sibling but has a panel
 *  directly above/below it (aligned 2×2), the tree is first turned so that vertical neighbour fills instead. */
export function remove(t: Tile, id: number): Tile | null {
  if (t.t === "leaf") return t.id === id ? null : t;
  if (isQuad(t) && t.a.dir === "row" && Math.abs(t.a.r - t.b.r) < 0.005 && [t.a.a, t.a.b, t.b.a, t.b.b].some((x) => x.t === "leaf" && x.id === id)) {
    return remove(transpose(t), id);
  }
  if (t.a.t === "leaf" && t.a.id === id) return t.b;
  if (t.b.t === "leaf" && t.b.id === id) return t.a;
  const a = remove(t.a, id), b = remove(t.b, id);
  if (!a) return b;
  if (!b) return a;
  return { ...t, a, b };
}

/** Arrange panels in a preset: 2×2 (columns first, so a closed lower panel is filled from above),
 *  1+2, 3 side by side, or an automatic near-square grid for any other count. */
export function preset(name: string, list: number[]): Tile {
  const L = list.map(leaf);
  if (name === "2x2" && L.length === 4) return split("row", split("col", L[0], L[2]), split("col", L[1], L[3]));
  if (name === "1p2" && L.length === 3) return split("row", L[0], split("col", L[1], L[2]), 0.565);
  if (name === "3x1" && L.length === 3) return split("row", L[0], split("row", L[1], L[2]), 1 / 3);
  return grid(L);
}

function grid(L: Tile[]): Tile {
  const cols = Math.ceil(Math.sqrt(L.length));
  const rows: Tile[] = [];
  for (let i = 0; i < L.length; i += cols) rows.push(chain("row", L.slice(i, i + cols)));
  return chain("col", rows);
}

/** Equal slices: n tiles nested so each gets 1/n of the space. */
function chain(dir: "row" | "col", L: Tile[]): Tile {
  if (L.length === 1) return L[0];
  return split(dir, L[0], chain(dir, L.slice(1)), 1 / L.length);
}

/** Keep the tree in step with the panel list: drop unknown ids, add missing ones beside the last panel. */
export function reconcile(t: Tile | null, list: number[]): Tile | null {
  let out = t;
  for (const id of t ? ids(t) : []) if (!list.includes(id)) out = out && remove(out, id);
  for (const id of list) {
    if (out && ids(out).includes(id)) continue;
    const last = out ? ids(out).at(-1)! : null;
    out = out && last !== null ? insert(out, last, id, "row") : leaf(id);
  }
  return out;
}

/** Path to a split node: string of "a"/"b" steps from the root. */
export function at(t: Tile, path: string): Tile {
  return [...path].reduce((n, s) => (n.t === "split" ? (s === "a" ? n.a : n.b) : n), t);
}

export function replace(t: Tile, path: string, n: Tile): Tile {
  if (!path) return n;
  if (t.t === "leaf") return t;
  return path[0] === "a" ? { ...t, a: replace(t.a, path.slice(1), n) } : { ...t, b: replace(t.b, path.slice(1), n) };
}

/** Every split with its rectangle and path (for drawing border handles). */
export function splits(t: Tile, box: Rect = { x0: 0, x1: 1, y0: 0, y1: 1 }, path = "", out: { node: Tile & { t: "split" }; box: Rect; path: string }[] = []) {
  if (t.t === "leaf") return out;
  out.push({ node: t, box, path });
  const [a, b] = halves(t, box);
  splits(t.a, a, path + "a", out);
  splits(t.b, b, path + "b", out);
  return out;
}

/** Rename panel ids (used when panels are renumbered 1…n). */
export function mapIds(t: Tile, map: Map<number, number>): Tile {
  if (t.t === "leaf") return leaf(map.get(t.id) ?? t.id);
  return { ...t, a: mapIds(t.a, map), b: mapIds(t.b, map) };
}

export type Side = "left" | "right" | "top" | "bottom";

/** Swap two panels' places (drop in the middle of another panel). */
export function swap(t: Tile, a: number, b: number): Tile {
  return mapIds(t, new Map([[a, b], [b, a]]));
}

/** Move a panel next to another (drop on an edge): it leaves its place (the neighbour fills it) and takes
 *  half of the target on that side. */
export function moveTo(t: Tile, id: number, target: number, side: Side): Tile {
  if (id === target) return t;
  const rest = remove(t, id);
  if (!rest) return t;
  const dir = side === "left" || side === "right" ? "row" : "col";
  const first = side === "left" || side === "top";
  const wrap = (n: Tile): Tile => {
    if (n.t === "leaf") return n.id === target ? (first ? split(dir, leaf(id), n) : split(dir, n, leaf(id))) : n;
    return { ...n, a: wrap(n.a), b: wrap(n.b) };
  };
  return wrap(rest);
}
