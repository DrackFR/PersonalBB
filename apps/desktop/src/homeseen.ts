// "Since you were last here" for HOME's alerts card: the app writes the time it was last open (a heartbeat in
// localStorage, a per-viewer convenience), and each launch keeps the value it found, for the whole session, in
// sessionStorage — so a window reload does not move the mark, and the alerts fired while the app was closed stay in
// view until the user marks them seen (markSeen) or the app is closed again. Every access is guarded: without storage
// the card falls back to the worker's default (the last 24 h).
import { load, save } from "./state";

const LAST_KEY = "pbb.home.lastSeen";
const SESSION_KEY = "pbb.home.since";
const BEAT_MS = 30_000;

const session = (): Storage | null => { try { return sessionStorage; } catch { return null; } };

function initial(): string | null {
  const s = session();
  try {
    const kept = s?.getItem(SESSION_KEY);
    if (kept !== null && kept !== undefined) return kept || null;     // "" = no earlier launch was recorded
  } catch { /* storage blocked */ }
  const last = load<string | null>(LAST_KEY, null);
  const since = typeof last === "string" && !Number.isNaN(Date.parse(last)) ? last : null;
  try { s?.setItem(SESSION_KEY, since ?? ""); } catch { /* storage blocked */ }
  return since;
}

let since: string | null = initial();

/** ISO time to pass as /api/home `since` (null = let the worker use its default of the last 24 h). */
export const sinceSeen = (): string | null => since;

/** The user has seen everything up to now: later alerts are the only ones HOME lists. */
export function markSeen(): string {
  since = new Date().toISOString();
  try { session()?.setItem(SESSION_KEY, since); } catch { /* storage blocked */ }
  return since;
}

// ------------------------------------------------------------------ "Needs attention": reviewed marks (PBB-14)
// The HOME attention card's "Mark reviewed" keeps, per item id, the worker's `reason_sig` (a digest of the item's
// reasons and events) and, optionally, the reason/event keys themselves. An item stays reviewed only while its reasons
// are the ones the user saw (the same sig, or a subset of the stored keys); a new reason or event changes the sig and
// the item resurfaces. A per-viewer convenience in localStorage (guarded: without storage the marks live for this load).

const REVIEWED_KEY = "pbb.home.reviewed.v1";
const REVIEWED_MAX = 300;

export interface ReviewedMark { id: string; sig: string; at: string; keys?: string[] }
type ReviewedMap = Record<string, { sig: string; at: string; keys?: string[] }>;

function loadReviewed(): ReviewedMap {
  const raw = load<unknown>(REVIEWED_KEY, null);
  const out: ReviewedMap = {};
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out;
  for (const [id, v] of Object.entries(raw as Record<string, any>)) {
    if (!v || typeof v.sig !== "string" || typeof v.at !== "string") continue;
    const keys = Array.isArray(v.keys) ? v.keys.filter((k: unknown): k is string => typeof k === "string").slice(0, 200) : undefined;
    out[id] = keys ? { sig: v.sig, at: v.at, keys } : { sig: v.sig, at: v.at };
  }
  return out;
}

let reviewed: ReviewedMap = loadReviewed();

function persistReviewed(): void {
  const ids = Object.keys(reviewed);
  if (ids.length > REVIEWED_MAX) {   // keep the newest marks
    ids.sort((a, b) => (reviewed[a].at < reviewed[b].at ? 1 : reviewed[a].at > reviewed[b].at ? -1 : 0));
    for (const id of ids.slice(REVIEWED_MAX)) delete reviewed[id];
  }
  save(REVIEWED_KEY, reviewed);
}

/** True only while `id` is marked reviewed for these reasons: the same `reasonSig`, or — when the caller passes the
 *  item's reason/event keys and the mark stored some — no key the user has not seen yet. A new reason resurfaces it. */
export function isReviewed(id: string, reasonSig: string, keys?: readonly string[]): boolean {
  const r = reviewed[id];
  if (!r) return false;
  if (r.sig === reasonSig) return true;
  if (!keys || !r.keys) return false;
  const seen = new Set(r.keys);
  return keys.length > 0 && keys.every((k) => seen.has(k));
}

/** Mark `id` reviewed for its current reasons (the worker's reason_sig; optional reason/event keys). */
export function markReviewed(id: string, reasonSig: string, keys?: readonly string[]): ReviewedMark {
  const at = new Date().toISOString();
  reviewed[id] = keys && keys.length ? { sig: reasonSig, at, keys: [...new Set(keys)].slice(0, 200) } : { sig: reasonSig, at };
  persistReviewed();
  return { id, ...reviewed[id] };
}

/** Remove one mark (the item shows again), or every mark without an id. */
export function clearReviewed(id?: string): void {
  if (id === undefined) reviewed = {};
  else delete reviewed[id];
  persistReviewed();
}

/** Every mark, newest first. */
export function listReviewed(): ReviewedMark[] {
  return Object.entries(reviewed).map(([id, r]) => ({ id, ...r })).sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : a.id.localeCompare(b.id)));
}

let started = false;
/** Keep LAST_KEY at "now" while the app is open (main window only): every 30 s, and when the window is hidden or closed. */
export function startSeen(): void {
  if (started) return;
  started = true;
  const beat = () => save(LAST_KEY, new Date().toISOString());
  beat();
  setInterval(beat, BEAT_MS);
  addEventListener("pagehide", beat);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") beat(); });
}
