// Snapped layout: panels are leaves of a split tree. A split puts two children side by side ("row",
// vertical border) or stacked ("col", horizontal border) at a ratio. Moving a border only resizes the two
// sides of that split; closing a panel lets its neighbour take the space; adding one halves the active panel.
// A leaf with a negative id is an empty zone (the free desktop shows through): snapping one window to the left half
// leaves the right half empty until another window is snapped there (see dropAt).

export type Tile = { t: "leaf"; id: number } | { t: "split"; dir: "row" | "col"; r: number; a: Tile; b: Tile };
export interface Rect { x0: number; x1: number; y0: number; y1: number }

export const leaf = (id: number): Tile => ({ t: "leaf", id });
export const split = (dir: "row" | "col", a: Tile, b: Tile, r = 0.5): Tile => ({ t: "split", dir, r, a, b });

/** Every leaf id, empty zones (negative) included. */
export function leaves(t: Tile): number[] {
  return t.t === "leaf" ? [t.id] : [...leaves(t.a), ...leaves(t.b)];
}

/** Panel ids in the layout (empty zones left out). */
export function ids(t: Tile): number[] {
  return leaves(t).filter((id) => id > 0);
}

export const isHole = (t: Tile) => t.t === "leaf" && t.id < 0;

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

// ---- empty zones and Windows-style snapping

export type Zone = "left" | "right" | "top" | "bottom" | "tl" | "tr" | "bl" | "br";
/** Where a dragged window lands: a desktop zone (half or quarter), or a leaf of the layout (beside it, or "center" =
 *  take its place: swap with a snapped window, fill an empty zone). */
export type Target = { zone: Zone } | { at: number; side: Side | "center" };

const EPS = 1e-6;
const FULL: Rect = { x0: 0, x1: 1, y0: 0, y1: 1 };
const area = (r: Rect) => (r.x1 - r.x0) * (r.y1 - r.y0);
const inside = (z: Rect, r: Rect) => z.x0 >= r.x0 - EPS && z.x1 <= r.x1 + EPS && z.y0 >= r.y0 - EPS && z.y1 <= r.y1 + EPS;

/** Fractional rectangle of a desktop zone. */
export function zoneRect(z: Zone): Rect {
  const x = z === "left" || z === "tl" || z === "bl" ? [0, 0.5] : z === "right" || z === "tr" || z === "br" ? [0.5, 1] : [0, 1];
  const y = z === "top" || z === "tl" || z === "tr" ? [0, 0.5] : z === "bottom" || z === "bl" || z === "br" ? [0.5, 1] : [0, 1];
  return { x0: x[0], x1: x[1], y0: y[0], y1: y[1] };
}

/** Replace one leaf (panel or empty zone) by a subtree. */
export function replaceLeaf(t: Tile, id: number, n: Tile): Tile {
  if (t.t === "leaf") return t.id === id ? n : t;
  return { ...t, a: replaceLeaf(t.a, id, n), b: replaceLeaf(t.b, id, n) };
}

/** Merge neighbouring empty zones; a layout that is all empty is no layout (null). */
export function tidy(t: Tile | null): Tile | null {
  if (!t) return null;
  const merge = (n: Tile): Tile => {
    if (n.t === "leaf") return n;
    const a = merge(n.a), b = merge(n.b);
    return isHole(a) && isHole(b) ? a : { ...n, a, b };
  };
  const m = merge(t);
  return isHole(m) ? null : m;
}

/** Close every empty zone: its neighbours take the space. */
export function compact(t: Tile | null): Tile | null {
  let out = t;
  for (const id of t ? leaves(t) : []) if (id < 0) out = out && remove(out, id);
  return out;
}

/** Drop panels that no longer exist (empty zones stay; unlike reconcile, nothing is added). */
export function prune(t: Tile | null, list: number[]): Tile | null {
  let out = t;
  for (const id of t ? ids(t) : []) if (!list.includes(id)) out = out && remove(out, id);
  return tidy(out);
}

/** New empty-zone leaves with ids below every id already used in the given trees. */
function holeMaker(...trees: (Tile | null)[]): () => Tile {
  let n = Math.min(0, ...trees.flatMap((t) => (t ? leaves(t) : [])));
  return () => leaf(--n);
}

/** Cut the area z out of the empty rectangle r: the window takes z, the rest stays empty. */
function carve(r: Rect, z: Rect, w: number, hole: () => Tile): Tile {
  const fx = (v: number) => (v - r.x0) / (r.x1 - r.x0), fy = (v: number) => (v - r.y0) / (r.y1 - r.y0);
  if (z.x0 > r.x0 + EPS) return split("row", hole(), carve({ ...r, x0: z.x0 }, z, w, hole), fx(z.x0));
  if (z.x1 < r.x1 - EPS) return split("row", carve({ ...r, x1: z.x1 }, z, w, hole), hole(), fx(z.x1));
  if (z.y0 > r.y0 + EPS) return split("col", hole(), carve({ ...r, y0: z.y0 }, z, w, hole), fy(z.y0));
  if (z.y1 < r.y1 - EPS) return split("col", carve({ ...r, y1: z.y1 }, z, w, hole), hole(), fy(z.y1));
  return leaf(w);
}

/** Put panel w next to leaf `at` on one side (the two share at's space). */
function beside(t: Tile, w: number, at: number, side: Side): Tile {
  const dir = side === "left" || side === "right" ? "row" : "col";
  const first = side === "left" || side === "top";
  return replaceLeaf(t, at, first ? split(dir, leaf(w), leaf(at)) : split(dir, leaf(at), leaf(w)));
}

/** Panel w (not in t) snapped to a desktop zone. An empty zone that holds the area gives exactly that area. A half
 *  over panels pushes the whole layout into the other half (its empty zones close up). A corner over panels splits
 *  the panel under it on the side that comes closest to the quarter. */
function snapZone(t: Tile | null, w: number, zone: Zone, hole: () => Tile): Tile {
  const z = zoneRect(zone);
  if (!t) return carve(FULL, z, w, hole);
  const r = [...rects(t)];
  const empty = r.find(([id, b]) => id < 0 && inside(z, b));
  if (empty) return replaceLeaf(t, empty[0], carve(empty[1], z, w, hole));
  if (zone.length > 2) {
    const rest = compact(t);
    if (!rest) return carve(FULL, z, w, hole);
    const dir = zone === "left" || zone === "right" ? "row" : "col";
    return zone === "left" || zone === "top" ? split(dir, leaf(w), rest) : split(dir, rest, leaf(w));
  }
  const cx = (z.x0 + z.x1) / 2, cy = (z.y0 + z.y1) / 2;
  const [id, b] = r.find(([, b]) => cx >= b.x0 - EPS && cx <= b.x1 + EPS && cy >= b.y0 - EPS && cy <= b.y1 + EPS)!;
  if (id < 0) return replaceLeaf(t, id, leaf(w));
  const h: Side = zone[1] === "l" ? "left" : "right", v: Side = zone[0] === "t" ? "top" : "bottom";
  const half = (s: Side): Rect => {
    const mx = (b.x0 + b.x1) / 2, my = (b.y0 + b.y1) / 2;
    return s === "left" ? { ...b, x1: mx } : s === "right" ? { ...b, x0: mx } : s === "top" ? { ...b, y1: my } : { ...b, y0: my };
  };
  const off = (a: Rect) => Math.abs(a.x0 - z.x0) + Math.abs(a.x1 - z.x1) + Math.abs(a.y0 - z.y0) + Math.abs(a.y1 - z.y1);
  return beside(t, w, id, off(half(h)) <= off(half(v)) ? h : v);
}

/** Sibling subtree of a leaf (null at the root or when absent). */
function sibling(t: Tile, id: number): Tile | null {
  if (t.t === "leaf") return null;
  if (t.a.t === "leaf" && t.a.id === id) return t.b;
  if (t.b.t === "leaf" && t.b.id === id) return t.a;
  return sibling(t.a, id) ?? sibling(t.b, id);
}

/** Snap panel w (free, or already in the layout) onto a target. The panel's old place is held empty while the drop
 *  is resolved, so the layout aimed at does not shift, and is then given to its neighbours (kept empty only when the
 *  moved panel itself would take it back). "center" on a snapped panel swaps the two; when w was free, that panel is
 *  returned as `evicted` (it becomes a free window). */
export function dropAt(t0: Tile | null, w: number, target: Target): { tree: Tile | null; evicted?: number } {
  const hole = holeMaker(t0);
  let t = t0;
  let slot: number | null = null;
  if (t && ids(t).includes(w)) {
    const h = hole() as Tile & { t: "leaf" };
    slot = h.id;
    t = replaceLeaf(t, w, h);
  }
  let evicted: number | undefined;
  if ("zone" in target) t = snapZone(t, w, target.zone, hole);
  else {
    const { at, side } = target;
    if (!t || at === w || !leaves(t).includes(at)) return { tree: t0 };
    if (at < 0) t = replaceLeaf(t, at, leaf(w));
    else if (side === "center") {
      t = replaceLeaf(t, at, leaf(w));
      if (slot !== null) {
        t = replaceLeaf(t, slot, leaf(at));
        slot = null;
      } else evicted = at;
    } else t = beside(t, w, at, side);
  }
  if (slot !== null && t) {
    const s = sibling(t, slot);
    if (!(s && s.t === "leaf" && s.id === w)) t = remove(t, slot);
  }
  return { tree: tidy(t), evicted };
}

/** A new panel joins the layout: the largest empty zone, else half of panel `at` (or of the largest panel), split
 *  across its longer side (aspect = desktop width / height). */
export function autoInsert(t: Tile | null, w: number, at: number | null, aspect = 1): Tile {
  if (!t) return leaf(w);
  const r = [...rects(t)];
  const empty = r.filter(([id]) => id < 0).sort((a, b) => area(b[1]) - area(a[1]))[0];
  if (empty) return tidy(replaceLeaf(t, empty[0], leaf(w)))!;
  const own = r.find(([id]) => id === at && id > 0) ?? r.filter(([id]) => id > 0).sort((a, b) => area(b[1]) - area(a[1]))[0];
  const [id, b] = own;
  return insert(t, id, w, (b.x1 - b.x0) * aspect >= b.y1 - b.y0 ? "row" : "col");
}

/** A saved split tree checked before use (pbb.tree, a workspace's tree): null when it is not a well-formed tree
 *  (unknown node, non-integer or zero id, a ratio that is not a finite number, a panel id twice); ratios are kept
 *  within 0.05…0.95 so no side collapses to nothing. */
export function validTree(t: unknown): Tile | null {
  const seen = new Set<number>();
  const walk = (n: unknown): Tile | null => {
    if (!n || typeof n !== "object") return null;
    const o = n as Record<string, unknown>;
    if (o.t === "leaf") {
      const id = o.id;
      if (typeof id !== "number" || !Number.isInteger(id) || id === 0 || seen.has(id)) return null;
      seen.add(id);
      return leaf(id);
    }
    if (o.t !== "split" || (o.dir !== "row" && o.dir !== "col") || typeof o.r !== "number" || !Number.isFinite(o.r)) return null;
    const a = walk(o.a), b = a && walk(o.b);
    return a && b ? split(o.dir, a, b, Math.min(Math.max(o.r, 0.05), 0.95)) : null;
  };
  return walk(t);
}
