// Running quotes by push (PL-3): the consumer pattern "push when connected, the existing poll otherwise".
//
// liveQuotes(onTick) follows topic quote:<ID> (ID as /api/quotes takes it: macroId(sec) ?? sec, upper-cased) for each security
// it is told to want, turns every update — a row of /api/quotes, pushed by the worker's quote producer (pushproducers.py) —
// into a Tick, and hands it to onTick. covers(sec) is true only while the push stream is up and that topic is synced, so the
// poller asks the worker only for the rest; when the stream drops, covers() turns false and the next poll round asks for
// everything again (onLive lets the poller run that round at once). Meant for quotestream.ts's polling window (BA-3: the
// leader of "pbb-quotes"); the patch that wires it is in docs/push.md.
import { macroId } from "../command";
import { isLive, onLive, subscribe } from "./livehub";
import { rowTick, type QuoteRow, type Tick } from "./quotetick";
import { quoteTopic } from "./quotelive-core";

export { quoteTopic } from "./quotelive-core";

export interface LiveQuotes {
  /** The securities to follow now (replaces the previous list). */
  want(secs: readonly string[]): void;
  /** Whether `sec` is pushed right now (the poller may skip it). */
  covers(sec: string): boolean;
  stop(): void;
}

export function liveQuotes(onTick: (t: Tick) => void, onChange?: (live: boolean) => void): LiveQuotes {
  const subs = new Map<string, () => void>();
  const off = onChange ? onLive(onChange) : () => {};
  const topic = (sec: string) => quoteTopic(sec, macroId);
  return {
    want(secs) {
      const next = new Set(secs);
      for (const [sec, unsub] of subs) if (!next.has(sec)) { unsub(); subs.delete(sec); }
      for (const sec of next) {
        if (subs.has(sec)) continue;
        subs.set(sec, subscribe(topic(sec), (u) => {
          const t = rowTick(sec, u.data as unknown as QuoteRow, Date.now());
          if (t) onTick(t);
        }));
      }
    },
    covers: (sec) => subs.has(sec) && isLive(topic(sec)),
    stop() {
      for (const unsub of subs.values()) unsub();
      subs.clear();
      off();
    },
  };
}
