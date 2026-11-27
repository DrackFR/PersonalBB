// Launchpad component windows: LP / BLP lines, tokens, stored sessions and views, placement, tiling, undo. Run: pnpm test.
import assert from "node:assert/strict";
import { snapLpRect } from "../src/lp-dock-core.ts";
import { type LpWin, LpHistory, areaBelow, cascadeRects, cleanSession, cleanViews, cleanWin, diffWins, fitIn, freshTokens, isLpToken, newLpToken, nextName, parseLp, placeNew,
         sameRect, tileRects, tokenTime } from "../src/lpwin-core.ts";

let n = 0;
const ok = (name: string, f: () => void) => { f(); n++; console.log("ok -", name); };
const A = { x: 0, y: 0, w: 1920, h: 1032 };
const win = (token: string, x = 0, y = 0, fn = "W"): LpWin => ({ token, rect: { x, y, w: 820, h: 560 }, panel: { id: 1, group: null, pinned: false, ctx: { fn, tails: [] }, back: [] } });

ok("LP opens the Launcher, LP OFF closes it, BLP opens the active function, LP <command> opens that command", () => {
  for (const s of ["LP", " lp ", "LP OPEN", "LP LAUNCHER", "BLP OPEN", "LP ABRIR"]) assert.deepEqual(parseLp(s), { act: "open" }, s);
  for (const s of ["LP OFF", "blp off", "LP FECHAR"]) assert.deepEqual(parseLp(s), { act: "close" }, s);
  assert.deepEqual(parseLp("BLP"), { act: "component", cmd: null });
  assert.deepEqual(parseLp("BLP WEI"), { act: "component", cmd: "WEI" });
  assert.deepEqual(parseLp("LP PETR4 GP"), { act: "component", cmd: "PETR4 GP" });
});
ok("a security named LP or BLP is not the Launchpad, nor is any other line", () => {
  for (const s of ["LP US DES", "BLP US", "LP EQUITY", "LPX", "BLPA GP", "HELP LP", ""]) assert.equal(parseLp(s), null, s);
});
ok("tokens are told apart from the terminal's own pop-outs and carry when they were made", () => {
  const t0 = 1_800_000_000_000, a = newLpToken(t0), b = newLpToken(t0);
  assert.notEqual(a, b);
  assert.ok(isLpToken(a) && /^[a-z0-9-]+$/.test(a), "usable in a Tauri window label");
  assert.equal(tokenTime(a), t0);
  for (const x of ["mwvk2s7g1", "m1r0", "", null, undefined]) assert.equal(isLpToken(x), false);
  assert.equal(tokenTime("m1r0"), 0);
});
ok("a stored session is read back, its broken parts dropped", () => {
  const w = win("lp-a-1", 10, 20, "FIRS");
  const s = cleanSession({ view: "Mine", saved: true, dirty: true, cur: 7, pages: [{ name: "P", windows: [w, { rect: {} }, null, { panel: {}, rect: { x: 1, y: 2, w: "3", h: 4 } }] }, 5] }, "View 1");
  assert.equal(s.view, "Mine");
  assert.ok(s.saved && s.dirty && !s.exited);
  assert.equal(s.cur, 0);
  assert.equal(s.pages.length, 1);
  assert.equal(s.pages[0].windows.length, 1);
  assert.equal(s.pages[0].windows[0].panel.ctx?.fn, "FIRS");
  for (const raw of [null, 3, [], "x", { pages: {} }]) {
    const e = cleanSession(raw, "View 1");
    assert.deepEqual([e.view, e.saved, e.cur, e.pages], ["View 1", false, 0, [{ name: "Page 1", windows: [] }]]);
  }
});
ok("a window never comes back smaller than the smallest size, nor as a panel of the desk", () => {
  const w = cleanWin({ token: "other", rect: { x: 5, y: 6, w: 10, h: 10 }, panel: { id: 9, group: "A", ctx: { fn: "GP" }, float: { x: 0 }, detached: "t", z: 3 } })!;
  assert.deepEqual([w.rect.w, w.rect.h], [420, 300]);
  assert.ok(isLpToken(w.token), "a token of another kind is replaced");
  assert.deepEqual([w.panel.id, w.panel.group, w.panel.float, w.panel.detached, w.panel.z, w.panel.ctx?.tails], [1, "A", undefined, undefined, undefined, []]);
});
ok("views: malformed storage gives no views; reopened windows get tokens of their own", () => {
  assert.deepEqual(cleanViews([1, 2]), {});
  const v = cleanViews({ Desk: { cur: 1, pages: [{ name: "A", windows: [] }, { name: "B", windows: [win("lp-x-1")] }] }, "": {} });
  assert.deepEqual(Object.keys(v), ["Desk"]);
  assert.equal(v.Desk.cur, 1);
  const again = freshTokens(v.Desk.pages[1].windows);
  assert.notEqual(again[0].token, "lp-x-1");
  assert.deepEqual(again[0].rect, v.Desk.pages[1].windows[0].rect);
});
ok("the next view name is the first free one, whatever the case", () => {
  assert.equal(nextName(["View 1", "view 2", "View 4"], "View"), "View 3");
  assert.equal(nextName([], "View"), "View 1");
});
ok("a new component goes to the emptiest spot, on the screen; a full screen cascades from the last one", () => {
  const first = placeNew({ w: 820, h: 560 }, [], A);
  assert.deepEqual(first, { x: 8, y: 8, w: 820, h: 560 });
  const second = placeNew({ w: 820, h: 560 }, [first], A);
  assert.ok(second.x >= first.x + first.w || second.y >= first.y + first.h, "beside or under the first");
  const full = [{ x: 0, y: 0, w: 1920, h: 1032 }];
  assert.deepEqual(placeNew({ w: 820, h: 560 }, full, A), { x: 28, y: 28, w: 820, h: 560 });
  const left = { x: -1920, y: 0, w: 1920, h: 1080 }; // a monitor at the left of the main one
  const there = placeNew({ w: 820, h: 560 }, [], left);
  assert.ok(there.x >= -1920 && there.x + there.w <= 0);
});
ok("windows are kept on the screen", () => {
  assert.deepEqual(fitIn({ x: 5000, y: -900, w: 800, h: 500 }, A), { x: 1120, y: 0, w: 800, h: 500 });
  assert.deepEqual(fitIn({ x: 0, y: 0, w: 5000, h: 5000 }, A), { x: 0, y: 0, w: 1920, h: 1032 });
});
ok("tiling fills the screen without gaps or overlaps", () => {
  for (let k = 1; k <= 9; k++) for (const cols of [0, 2, 3]) {
    const r = tileRects(k, A, cols);
    assert.equal(r.length, k);
    assert.equal(r.reduce((s, b) => s + b.w * b.h, 0), A.w * A.h, `${k} in ${cols}`);
    for (let i = 0; i < k; i++) for (let j = i + 1; j < k; j++) {
      const a = r[i], b = r[j];
      assert.ok(a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y, `${k} in ${cols}: ${i} over ${j}`);
    }
  }
  assert.deepEqual(tileRects(0, A), []);
  assert.deepEqual(tileRects(3, A).map((r) => [r.x, r.y, r.w, r.h]), [[0, 0, 960, 516], [960, 0, 960, 516], [0, 516, 1920, 516]]);
});
ok("cascade steps down and right and starts over before leaving the screen", () => {
  const r = cascadeRects(40, A);
  assert.ok(r.every((b) => b.x >= 0 && b.y >= 0 && b.x + b.w <= A.w && b.y + b.h <= A.h));
  assert.deepEqual([r[1].x - r[0].x, r[1].y - r[0].y], [32, 32]);
});
ok("tiling leaves the Launcher's strip free when it sits along the top of that screen", () => {
  const bar = { x: 1276, y: 24, w: 548, h: 58 };
  assert.deepEqual(areaBelow(A, bar), { x: 0, y: 86, w: 1920, h: 946 });
  assert.deepEqual(areaBelow(A, { ...bar, y: 700 }), A);
  assert.deepEqual(areaBelow(A, { ...bar, x: 2400 }), A, "on another monitor");
  assert.deepEqual(areaBelow(A, null), A);
});
ok("undo and redo go through the arrangements; a new change drops the redo", () => {
  const h = new LpHistory(2), a = [win("lp-a-1")], b = [win("lp-a-1"), win("lp-b-1")], c = [win("lp-b-1")];
  assert.ok(!h.canUndo && !h.canRedo && h.undo(a) === null);
  h.push(a); // a → b
  h.push(b); // b → c
  assert.deepEqual(h.undo(c), b);
  assert.deepEqual(h.undo(b), a);
  assert.ok(!h.canUndo && h.canRedo);
  assert.deepEqual(h.redo(a), b);
  h.push(b);
  assert.ok(!h.canRedo);
  h.push(c); h.push(a); // the limit
  h.undo(a); h.undo(a);
  assert.equal(h.undo(a), null);
});
ok("what takes one arrangement to another: open, close, move", () => {
  const d = diffWins([win("lp-a-1"), win("lp-b-1", 100, 100)], [win("lp-b-1", 300, 100), win("lp-c-1")]);
  assert.deepEqual([d.open.map((w) => w.token), d.close, d.move.map((w) => w.token)], [["lp-c-1"], ["lp-a-1"], ["lp-b-1"]]);
  assert.ok(sameRect({ x: 0, y: 0, w: 10, h: 10 }, { x: 3, y: -3, w: 12, h: 8 }));
});
ok("moving aligns visible edges without changing size or leaving a gap", () => {
  const peer = { x: 120, y: 100, w: 450, h: 350 };
  const r = { x: 576, y: 104, w: 500, h: 320 };
  const snapped = snapLpRect(r, [peer], [A], "move");
  assert.deepEqual(snapped, { ...r, x: peer.x + peer.w, y: peer.y });
  assert.deepEqual(snapLpRect(snapped, [peer], [A], "move"), snapped);
});
ok("moving snaps a corner to a work area or the facing corner of a peer", () => {
  const r = { x: 7, y: 6, w: 450, h: 350 };
  assert.deepEqual(snapLpRect(r, [], [A], "move"), { ...r, x: 0, y: 0 });
  const peer = { x: 120, y: 100, w: 450, h: 350 };
  assert.deepEqual(snapLpRect({ ...r, x: 575, y: 445 }, [peer], [A], "move"), { ...r, x: 570, y: 450 });
});
ok("a window with no nearby edges stays put", () => {
  const r = { x: 470, y: 410, w: 450, h: 350 };
  const distantPeer = { x: 474, y: 80, w: 450, h: 295 };
  assert.deepEqual(snapLpRect(r, [distantPeer], [A], "move"), r);
});
ok("the closer of two valid edges wins, even when the peers are reordered", () => {
  const peers = [{ x: 99, y: 100, w: 440, h: 350 }, { x: 109, y: 100, w: 440, h: 350 }];
  const r = { x: 547, y: 120, w: 450, h: 350 };
  assert.deepEqual(snapLpRect(r, peers, [A], "move"), { ...r, x: 549 });
  assert.deepEqual(snapLpRect(r, [...peers].reverse(), [A], "move"), { ...r, x: 549 });
});
ok("magnets select the negative-coordinate monitor and use CSS reach at fractional scale", () => {
  const left = { x: -1600, y: -240, w: 1600, h: 1120 };
  const r = { x: -1591, y: -233, w: 650, h: 400 };
  assert.deepEqual(snapLpRect(r, [], [A, left], "move", 1.25), { ...r, x: -1600, y: -240 });
  assert.deepEqual(snapLpRect(r, [], [A, left], "move"), { ...r, y: -240 });
  const peer = { x: 0, y: 100, w: 500, h: 500 };
  const adjacent = { ...r, x: -656, y: 100 };
  assert.deepEqual(snapLpRect(adjacent, [peer], [A, left], "move", 1.25), { ...adjacent, x: -650 });
});
ok("resizing adjusts only the dragged edges and anchors the opposite corner", () => {
  const r = { x: 6, y: 7, w: 600, h: 500 };
  assert.deepEqual(snapLpRect(r, [], [A], "nw"), { x: 0, y: 0, w: 606, h: 507 });
  assert.deepEqual(snapLpRect(r, [], [A], "move"), { ...r, x: 0, y: 0 });
  assert.deepEqual(snapLpRect(r, [], [A], "se"), r);
  const peer = { x: 613, y: 100, w: 450, h: 350 };
  assert.deepEqual(snapLpRect(r, [peer], [A], "e"), { ...r, w: 607 });
});
ok("invalid closest edges cannot shrink a resize below the minimum or push a move off-screen", () => {
  const r = { x: 60, y: 100, w: 421, h: 301 };
  const peers = [{ x: 478, y: 100, w: 450, h: 350 }, { x: 488, y: 100, w: 450, h: 350 }];
  assert.deepEqual(snapLpRect(r, peers, [A], "e"), { ...r, w: 428 });
  assert.deepEqual(snapLpRect(r, [{ x: 65, y: 104, w: 450, h: 350 }], [A], "nw"), r);
  const edge = { ...r, x: 5 };
  assert.deepEqual(snapLpRect(edge, [{ x: -1, y: 100, w: 450, h: 350 }], [A], "move"), { ...edge, x: 0 });
});
ok("undo and redo distinguish physical placements even within the CSS layout tolerance", () => {
  const base = win("lp-a-1", -800, 100);
  const a = { ...base, physical: { x: -1000, y: 125, w: 1025, h: 700 } };
  const b = { ...base, physical: { ...a.physical, x: -999 } };
  const history = new LpHistory();
  history.push([a]);
  assert.deepEqual(diffWins([b], history.undo([b])!).move, [a]);
  assert.deepEqual(diffWins([a], history.redo([a])!).move, [b]);
});
console.log(`lpwin: ${n} ok`);
