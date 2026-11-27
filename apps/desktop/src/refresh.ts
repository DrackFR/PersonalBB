import { RefreshScheduler, type RefreshCallback, type RefreshInterval, type RefreshOptions } from "./refresh-core";

export type RefreshStop = (() => void) & { request(): void };
export type ViewRefresh = (ms: RefreshInterval, fn: RefreshCallback, opts?: RefreshOptions) => RefreshStop;

/** Schedule one visibility-aware follow-up, for a loader that decides whether to ask again. */
export function refreshAfter(every: ViewRefresh, ms: number, fn: RefreshCallback): () => void {
  const stop = every(ms, () => {
    stop();
    return fn();
  });
  return stop;
}

interface Target {
  users: number;
  intersecting: boolean;
  watch: MutationObserver;
}

function forDocument(doc: Document) {
  const win = doc.defaultView!;
  const scheduler = new RefreshScheduler({
    now: () => win.performance.now(),
    set: (delay, run) => {
      const id = win.setTimeout(run, Math.ceil(delay));
      return () => win.clearTimeout(id);
    },
  });
  const wake = () => scheduler.wake();
  const targets = new Map<HTMLElement, Target>();
  const observer = typeof IntersectionObserver === "function" ? new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const target = targets.get(entry.target as HTMLElement);
      if (target) target.intersecting = entry.isIntersecting;
    }
    wake();
  }) : null;
  // Without intersection events, an insertion or removal can still change a target's eligibility.
  const connections = observer ? null : new MutationObserver(wake);

  return {
    scheduler,
    observe(root: HTMLElement) {
      let target = targets.get(root);
      if (!target) {
        if (!targets.size) {
          doc.addEventListener("visibilitychange", wake);
          connections?.observe(doc, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
        }
        const watch = new MutationObserver(wake);
        watch.observe(root, { attributes: true, attributeFilter: ["hidden"] });
        target = { users: 0, intersecting: !observer, watch };
        targets.set(root, target);
        observer?.observe(root);
      }
      target.users++;
      const current = target;
      return {
        visible: () => doc.visibilityState === "visible" && root.isConnected && current.intersecting && !root.closest("[hidden]"),
        release: () => {
          if (--current.users) return;
          current.watch.disconnect();
          observer?.unobserve(root);
          targets.delete(root);
          if (!targets.size) {
            doc.removeEventListener("visibilitychange", wake);
            connections?.disconnect();
          }
        },
      };
    },
  };
}

const documents = new WeakMap<Document, ReturnType<typeof forDocument>>();

/** Share the document's alarm and intersection observer. Each registration belongs to its view's signal. */
export function viewRefresh(root: HTMLElement, signal: AbortSignal): ViewRefresh {
  return (ms, fn, opts) => {
    if (signal.aborted) return Object.assign(() => {}, { request() {} });
    const doc = root.ownerDocument;
    let refresh = documents.get(doc);
    if (!refresh) {
      refresh = forDocument(doc);
      documents.set(doc, refresh);
    }
    const target = refresh.observe(root);
    const job = refresh.scheduler.add(ms, fn, target.visible, opts);
    let stopped = false;
    const stop = () => {
      if (stopped) return;
      stopped = true;
      signal.removeEventListener("abort", stop);
      job.stop();
      target.release();
    };
    signal.addEventListener("abort", stop, { once: true });
    return Object.assign(stop, { request: job.request });
  };
}
