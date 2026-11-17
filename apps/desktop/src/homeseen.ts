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
