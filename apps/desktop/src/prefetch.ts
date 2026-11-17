// Warm-up of the next function's data while the pointer rests on its NEXT chip (nextsteps.ts decides the URL: public,
// read-only, the first request that function makes). One GET, discarded: the worker (and any request already in flight,
// which a click then shares) holds the answer. Debounced, at most two at a time, each URL at most once a minute, never
// while the worker is unreachable or the window is hidden. No side effects, nothing stored in the page.
import { api, linkHealth } from "./api";

const DELAY_MS = 250;
const REPEAT_MS = 60_000;
const MAX_PARALLEL = 2;
const done = new Map<string, number>();
let running = 0;

function warm(url: string): void {
  const at = done.get(url);
  if (at && Date.now() - at < REPEAT_MS) return;
  if (running >= MAX_PARALLEL || document.hidden || linkHealth().state === "down") return;
  done.set(url, Date.now());
  if (done.size > 100) done.delete(done.keys().next().value!);
  running++;
  api(url, { timeoutMs: 20_000 }).catch(() => undefined).finally(() => { running--; });
}

/** Event attributes for a NEXT chip / menu row (spread into `el`): hover or keyboard focus for DELAY_MS warms `url`.
 *  Nothing when there is no URL (the target's first request is not cheaply derivable). */
export function warmOnHover(url: string | null | undefined): Record<string, () => void> {
  if (!url) return {};
  let timer = 0;
  const start = () => { clearTimeout(timer); timer = window.setTimeout(() => warm(url), DELAY_MS); };
  const stop = () => clearTimeout(timer);
  return { onmouseenter: start, onmouseleave: stop, onfocus: start, onblur: stop };
}
