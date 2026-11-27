// Launchpad component windows: the parts without a DOM (launcher.ts, lpwindows.ts and panels.ts use them).
// A component is one panel in a window of its own on the Windows desktop, opened by the Launcher (or by BLP) and owned by
// it: the main window never lists, restores or takes back these windows. They are told apart by their token ("lp-…").
import type { Ctx } from "./types";
import type { WinRect } from "./windows";
import { MARKETS, QUALIFIERS } from "./command";
import { freeSpot, covered } from "./desktop";

// ------------------------------------------------------------------------------------------------------------ tokens
const PREFIX = "lp-";
export const isLpToken = (token: string | null | undefined): boolean => !!token?.startsWith(PREFIX);
let seq = 0;
export const newLpToken = (now = Date.now()): string => `${PREFIX}${now.toString(36)}-${(++seq).toString(36)}${Math.random().toString(36).slice(2, 5)}`;
/** When a token was made (ms), 0 for anything else. */
export const tokenTime = (token: string): number => parseInt(/^lp-([0-9a-z]+)-/.exec(token)?.[1] ?? "0", 36) || 0;

// ---------------------------------------------------------------------------------------------------------- commands
export type LpCommand =
  | { act: "open" | "close" }
  /** Open `cmd` (null: the active panel's function) as a component window. */
  | { act: "component"; cmd: string | null };

const OPEN = new Set(["OPEN", "ABRIR", "ON", "LAUNCHER"]), CLOSE = new Set(["OFF", "FECHAR", "CLOSE"]);

/** LP / BLP lines: LP opens the Launcher, LP OFF closes it, BLP opens the active function as a component, "LP PETR4 GP" /
 *  "BLP WEI" opens that command as one. Null: not such a line ("LP US DES" is the security LP). */
export function parseLp(input: string): LpCommand | null {
  const m = /^\s*(B?LP)(?:\s+(.+?))?\s*$/i.exec(input);
  if (!m) return null;
  const rest = (m[2] ?? "").toUpperCase();
  if (!rest) return m[1].toUpperCase() === "LP" ? { act: "open" } : { act: "component", cmd: null };
  if (OPEN.has(rest)) return { act: "open" };
  if (CLOSE.has(rest)) return { act: "close" };
  const first = rest.split(/\s+/)[0];
  if (Object.prototype.hasOwnProperty.call(MARKETS, first) || QUALIFIERS.has(first)) return null;
  return { act: "component", cmd: m[2]!.trim() };
}

// ------------------------------------------------------------------------------------------------------------ windows
/** A component's panel as stored under pbb.solo.<token> (panels.ts PanelState; what else it holds travels untouched). */
export interface LpPanel { id: number; group: string | null; pinned: boolean; ctx: Ctx | null; back: Ctx[]; [k: string]: unknown }
export interface LpWin {
  token: string;
  panel: LpPanel;
  rect: WinRect;
  /** Exact native placement in undo history only. Saved views still use CSS coordinates. */
  physical?: WinRect;
}
export interface LpPage { name: string; windows: LpWin[] }
/** A saved view: its pages and the one open. */
export interface LpView { cur: number; pages: LpPage[] }
/** The Launcher as it is now (kept as it changes, so it comes back as it was). */
export interface LpSession extends LpView {
  view: string;
  /** The view has been saved under its name ("(New view)" until then). */
  saved: boolean;
  /** Windows or pages changed since the last save. */
  dirty: boolean;
  /** Left with "Exit Launchpad": every window of the open page comes back, whatever happened to its storage. */
  exited: boolean;
}

export const MIN_W = 420, MIN_H = 300;

const isObj = (x: unknown): x is Record<string, unknown> => !!x && typeof x === "object" && !Array.isArray(x);
const num = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);

export function cleanRect(x: unknown): WinRect | null {
  if (!isObj(x) || !num(x.x) || !num(x.y) || !num(x.w) || !num(x.h)) return null;
  return { x: x.x, y: x.y, w: Math.max(MIN_W, x.w), h: Math.max(MIN_H, x.h) };
}

export function cleanWin(x: unknown): LpWin | null {
  if (!isObj(x) || !isObj(x.panel)) return null;
  const rect = cleanRect(x.rect), p = x.panel;
  if (!rect) return null;
  const ctx = isObj(p.ctx) && typeof p.ctx.fn === "string" ? { ...p.ctx, tails: Array.isArray(p.ctx.tails) ? p.ctx.tails : [] } as Ctx : null;
  return { token: typeof x.token === "string" && isLpToken(x.token) ? x.token : newLpToken(), rect,
           panel: { ...p, id: 1, group: typeof p.group === "string" ? p.group : null, pinned: !!p.pinned, ctx, back: Array.isArray(p.back) ? p.back as Ctx[] : [],
                    detached: undefined, float: undefined, z: undefined } };
}

export const firstPage = (name: string): LpPage => ({ name, windows: [] });

function cleanPages(raw: unknown, page: string): LpPage[] {
  const out = (Array.isArray(raw) ? raw : []).filter(isObj).map((p, i) => ({
    name: typeof p.name === "string" && p.name ? p.name : `${page} ${i + 1}`,
    windows: (Array.isArray(p.windows) ? p.windows : []).map(cleanWin).filter((w): w is LpWin => !!w) }));
  return out.length ? out : [firstPage(`${page} 1`)];
}

const cleanCur = (cur: unknown, n: number) => (Number.isInteger(cur) ? Math.min(Math.max(cur as number, 0), n - 1) : 0);

/** A stored view; malformed parts are dropped (`page`: the word pages are named with). */
export function cleanView(raw: unknown, page = "Page"): LpView {
  const o = isObj(raw) ? raw : {};
  const pages = cleanPages(o.pages, page);
  return { cur: cleanCur(o.cur, pages.length), pages };
}

export function cleanViews(raw: unknown, page = "Page"): Record<string, LpView> {
  return isObj(raw) ? Object.fromEntries(Object.entries(raw).filter(([k]) => k).map(([k, v]) => [k, cleanView(v, page)])) : {};
}

export function cleanSession(raw: unknown, name: string, page = "Page"): LpSession {
  const o = isObj(raw) ? raw : {};
  return { ...cleanView(o, page), view: typeof o.view === "string" && o.view ? o.view : name, saved: !!o.saved, dirty: !!o.dirty, exited: !!o.exited };
}

/** The same windows under new tokens (a view opened twice must not share storage with itself). */
export const freshTokens = (list: LpWin[]): LpWin[] => list.map((w) => ({ ...structuredClone(w), token: newLpToken() }));

/** First free "View n" name. */
export function nextName(taken: Iterable<string>, base: string): string {
  const set = new Set([...taken].map((x) => x.toUpperCase()));
  for (let n = 1; ; n++) if (!set.has(`${base} ${n}`.toUpperCase())) return `${base} ${n}`;
}

// ---------------------------------------------------------------------------------------------------------- placement
/** Part of a screen windows may use (CSS px of the virtual desktop). */
export interface Area { x: number; y: number; w: number; h: number }

/** The area with the Launcher's own strip taken off when it sits along the top of the screen. */
export function areaBelow(a: Area, bar: WinRect | null): Area {
  if (!bar || bar.x + bar.w < a.x || bar.x > a.x + a.w || bar.y > a.y + Math.min(120, a.h * 0.15) || bar.y + bar.h < a.y) return a;
  const top = Math.max(a.y, Math.round(bar.y + bar.h + 4));
  return { ...a, y: top, h: a.y + a.h - top };
}

/** Moved and, when it must, shrunk into the area. */
export function fitIn(r: WinRect, a: Area): WinRect {
  const w = Math.max(MIN_W, Math.min(r.w, a.w)), h = Math.max(MIN_H, Math.min(r.h, a.h));
  return { w, h, x: Math.round(Math.max(a.x, Math.min(r.x, a.x + a.w - w))), y: Math.round(Math.max(a.y, Math.min(r.y, a.y + a.h - h))) };
}

/** Where a new component goes: the emptiest spot, or a step down and right from the window opened last when every spot
 *  covers much of the others. */
export function placeNew(size: { w: number; h: number }, open: WinRect[], a: Area, step = 28): WinRect {
  const w = Math.min(size.w, a.w), h = Math.min(size.h, a.h);
  const box = (r: WinRect) => ({ x: (r.x - a.x) / a.w, y: (r.y - a.y) / a.h, w: r.w / a.w, h: r.h / a.h });
  const others = open.map(box);
  const spot = freeSpot(w / a.w, h / a.h, others, 8 / a.w, 8 / a.h);
  const last = open[open.length - 1];
  if (last && covered(spot, others) > 0.25 * (w / a.w) * (h / a.h)) {
    const next = { x: last.x + step, y: last.y + step, w, h };
    return next.x + w <= a.x + a.w && next.y + h <= a.y + a.h ? fitIn(next, a) : fitIn({ x: a.x + 8, y: a.y + 8, w, h }, a);
  }
  return fitIn({ x: a.x + spot.x * a.w, y: a.y + spot.y * a.h, w, h }, a);
}

/** `n` windows side by side filling the area; the last row is stretched. `cols` 0 = the squarest grid. */
export function tileRects(n: number, a: Area, cols = 0): WinRect[] {
  if (n < 1) return [];
  const c = Math.max(1, Math.min(n, cols || Math.ceil(Math.sqrt(n)))), rows = Math.ceil(n / c);
  return Array.from({ length: n }, (_, i) => {
    const row = Math.floor(i / c), inRow = row === rows - 1 ? n - row * c : c, col = i - row * c;
    const x0 = Math.round((a.w * col) / inRow), x1 = Math.round((a.w * (col + 1)) / inRow), y0 = Math.round((a.h * row) / rows), y1 = Math.round((a.h * (row + 1)) / rows);
    return { x: a.x + x0, y: a.y + y0, w: x1 - x0, h: y1 - y0 };
  });
}

export function cascadeRects(n: number, a: Area, step = 32): WinRect[] {
  const w = Math.max(MIN_W, Math.min(a.w, Math.round(a.w * 0.5))), h = Math.max(MIN_H, Math.min(a.h, Math.round(a.h * 0.6)));
  const fits = Math.max(1, Math.min(Math.floor((a.w - w) / step), Math.floor((a.h - h) / step)) + 1);
  return Array.from({ length: n }, (_, i) => fitIn({ x: a.x + (i % fits) * step, y: a.y + (i % fits) * step, w, h }, a));
}

/** A box of fractions (a workspace's panel) on the area. */
export const boxRect = (b: { x: number; y: number; w: number; h: number }, a: Area): WinRect =>
  fitIn({ x: a.x + b.x * a.w, y: a.y + b.y * a.h, w: b.w * a.w, h: b.h * a.h }, a);

// --------------------------------------------------------------------------------------------------------- undo / redo
export const sameRect = (a: WinRect, b: WinRect, tol = 4) =>
  Math.abs(a.x - b.x) <= tol && Math.abs(a.y - b.y) <= tol && Math.abs(a.w - b.w) <= tol && Math.abs(a.h - b.h) <= tol;

/** What takes the open windows to the wanted ones. */
export function diffWins(now: LpWin[], want: LpWin[]): { open: LpWin[]; close: string[]; move: LpWin[] } {
  const cur = new Map(now.map((w) => [w.token, w])), wanted = new Set(want.map((w) => w.token));
  return { open: want.filter((w) => !cur.has(w.token)), close: now.filter((w) => !wanted.has(w.token)).map((w) => w.token),
           move: want.filter((w) => {
             const c = cur.get(w.token);
             if (!c) return false;
             return c.physical && w.physical ? !sameRect(c.physical, w.physical, 0) : !sameRect(c.rect, w.rect, w.physical ? 0 : 4);
           }) };
}

/** Window arrangements before the last changes: push the arrangement about to be left; undo / redo take the one now. */
export class LpHistory {
  private past: LpWin[][] = [];
  private future: LpWin[][] = [];
  private limit: number;
  constructor(limit = 30) { this.limit = limit; }
  get canUndo() { return this.past.length > 0; }
  get canRedo() { return this.future.length > 0; }
  push(before: LpWin[]) {
    this.past.push(structuredClone(before));
    if (this.past.length > this.limit) this.past.shift();
    this.future = [];
  }
  undo(now: LpWin[]): LpWin[] | null {
    const to = this.past.pop();
    if (!to) return null;
    this.future.push(structuredClone(now));
    return to;
  }
  redo(now: LpWin[]): LpWin[] | null {
    const to = this.future.pop();
    if (!to) return null;
    this.past.push(structuredClone(now));
    return to;
  }
  clear() { this.past = []; this.future = []; }
}

/** Whether a window's report shows a change the user made (moved or resized it — not to the place the Launcher asked —, or
 *  changed its function or security). The first report of a window only settles where it is. */
export function userChanged(o: { rect: WinRect; asked: WinRect; cmd: string | null }, rect: WinRect, cmd: string | null, first: boolean): boolean {
  if (first) return false;
  return (!sameRect(o.rect, rect) && !sameRect(o.asked, rect, 8)) || o.cmd !== cmd;
}

/** A view as a file another computer can import (Options › Export view). */
export const VIEW_FILE = "personalbb-lpview";
export function viewFile(views: Record<string, LpView>): string {
  return JSON.stringify({ type: VIEW_FILE, version: 1, views }, null, 1);
}

/** The views of an exported file (cleaned as stored ones), or an error text. Names already in `taken` get " (2)"… */
export function readViewFile(text: string, taken: readonly string[], page = "Page"): { views: Record<string, LpView> } | { error: string } {
  let raw: unknown;
  try { raw = JSON.parse(text); } catch { return { error: "json" }; }
  if (!isObj(raw) || raw.type !== VIEW_FILE || !isObj(raw.views)) return { error: "format" };
  const clean = cleanViews(raw.views, page);
  const used = [...taken];
  const out: Record<string, LpView> = {};
  for (const [name, v] of Object.entries(clean)) {
    if (!v.pages.some((p) => p.windows.length)) continue;
    let n = name, k = 2;
    while (used.some((u) => u.toUpperCase() === n.toUpperCase())) n = `${name} (${k++})`;
    used.push(n);
    out[n] = v;
  }
  return Object.keys(out).length ? { views: out } : { error: "empty" };
}
