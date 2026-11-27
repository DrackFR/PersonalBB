// The push channel's client rules (livehub.ts), without DOM, timers, fetch or channels: the NDJSON line splitter, the topic
// store (snapshot, delta, gap), the reconnect back-off, the visibility grace of wanted topics, the leader's merge of what the
// other windows want, and the messages between windows. Protocol: docs/push.md. Tests: tests/livehub.test.ts.
//
// Sequence rule (the worker's pushhub.py): every snapshot and delta carries the topic's `seq`; a delta also carries `prev`, the
// seq it applies onto. A delta whose `prev` is not this store's seq of the topic (or that comes before any snapshot) is a gap:
// it is NOT applied, the topic is marked out of sync, and the caller asks for a snapshot (once) — nothing is ever applied past
// a gap. Conflation on the worker makes seq jump (prev 4 → seq 9): that is not a gap, `prev` says so.

export const PROTOCOL = 1;
export const CHANNEL = "pbb-live";
export const LOCK = "pbb-live-leader";
/** A topic nobody shows is kept this long before it is unsubscribed (a tab switch, a panel scrolled away and back). */
export const GRACE_MS = 15_000;
/** Followers repeat what they want this often; the leader forgets a window's wants after the TTL (a closed or frozen window). */
export const WANT_EVERY_MS = 10_000;
export const WANT_TTL_MS = 35_000;
/** The leader is heard on every worker heartbeat (15 s) or update; a follower that hears nothing for this long stops trusting it. */
export const LEADER_SILENT_MS = 40_000;
/** The leader closes the stream when nothing has been wanted for this long (no idle connection to the worker). */
export const IDLE_CLOSE_MS = 30_000;
export const MAX_TOPICS = 512;
const TOPIC = /^[a-z][a-z0-9_]{0,23}(?::[A-Za-z0-9._\-=^:]{1,64})?$/;

export const validTopic = (t: string): boolean => TOPIC.test(t);

export type Fields = Record<string, unknown>;
export type ServerMsg =
  | { t: "hello"; v: number; conn: string; key: string; flush_ms: number; hb_ms: number; max_topics: number; topics: string[]; refused: { topic: string; reason: string }[] }
  | { t: "snap"; topic: string; seq: number; data: Fields }
  | { t: "delta"; topic: string; seq: number; prev: number; data: Fields; del?: string[] }
  | { t: "gone"; topic: string; reason: string }
  | { t: "hb"; ts: number }
  | { t: "bye"; reason: string };

/** What a subscriber receives: the topic's whole state after the change, and which fields changed (all of them on a snapshot). */
export interface Update { topic: string; data: Fields; changed: string[]; snapshot: boolean; seq: number }

export type Applied = { kind: "update"; update: Update } | { kind: "gap"; topic: string; first: boolean } | { kind: "gone"; topic: string } | null;

// ---------------------------------------------------------------- NDJSON

/** Splits a text stream into lines; a partial last line waits for the next chunk. */
export class LineSplitter {
  private buf = "";
  push(chunk: string): string[] {
    this.buf += chunk;
    const out: string[] = [];
    for (let i; (i = this.buf.indexOf("\n")) >= 0;) {
      const line = this.buf.slice(0, i).trim();
      this.buf = this.buf.slice(i + 1);
      if (line) out.push(line);
    }
    if (this.buf.length > 4 << 20) this.buf = ""; // a line over 4 MB is not ours: drop it rather than grow without end
    return out;
  }
}

export function parseMsg(line: string): ServerMsg | null {
  try {
    const m = JSON.parse(line);
    return m && typeof m === "object" && typeof m.t === "string" ? (m as ServerMsg) : null;
  } catch { return null; }
}

// ---------------------------------------------------------------- topic store

/** The topics this window has seen on the current connection: state, seq, and which ones wait for a snapshot after a gap. */
export class TopicStore {
  private states = new Map<string, { seq: number; data: Fields }>();
  private resyncing = new Set<string>();

  apply(m: ServerMsg): Applied {
    if (m.t === "snap") {
      const data = { ...(m.data ?? {}) };
      this.states.set(m.topic, { seq: m.seq, data });
      this.resyncing.delete(m.topic);
      return { kind: "update", update: { topic: m.topic, data, changed: Object.keys(data), snapshot: true, seq: m.seq } };
    }
    if (m.t === "delta") {
      const st = this.states.get(m.topic);
      if (!st || st.seq !== m.prev) {
        this.states.delete(m.topic);
        const first = !this.resyncing.has(m.topic);
        this.resyncing.add(m.topic);
        return { kind: "gap", topic: m.topic, first };
      }
      const data = { ...st.data, ...(m.data ?? {}) };
      for (const k of m.del ?? []) delete data[k];
      st.data = data;
      st.seq = m.seq;
      return { kind: "update", update: { topic: m.topic, data, changed: [...Object.keys(m.data ?? {}), ...(m.del ?? [])], snapshot: false, seq: m.seq } };
    }
    if (m.t === "gone") {
      this.forget(m.topic);
      return { kind: "gone", topic: m.topic };
    }
    return null;
  }

  /** A synced topic's state (never one waiting for its snapshot). */
  get(topic: string): { seq: number; data: Fields } | undefined { return this.states.get(topic); }
  synced(topic: string): boolean { return this.states.has(topic); }
  topics(): string[] { return [...this.states.keys()]; }
  forget(topic: string) { this.states.delete(topic); this.resyncing.delete(topic); }
  /** A new connection: every seq restarts from its snapshot. */
  reset() { this.states.clear(); this.resyncing.clear(); }
}

// ---------------------------------------------------------------- reconnect

/** Delay before reconnect attempt `failures` (1, 2, …): 1 s doubling to 30 s, with jitter in [50 %, 100 %] so windows and
 *  restarts do not reconnect in step; a worker's Retry-After (busy) is a floor. */
export function backoff(failures: number, random: () => number = Math.random, retryAfterMs = 0): number {
  const base = Math.min(30_000, 1000 * 2 ** Math.max(0, failures - 1));
  return Math.max(retryAfterMs, Math.round(base * (0.5 + 0.5 * random())));
}

/** The dead-peer deadline: no byte (heartbeats included) for this long means the connection is gone. */
export const silentDeadline = (hbMs: number): number => Math.round(hbMs * 2.5) + 5000;

// ---------------------------------------------------------------- visibility grace

/** Topics this window wants: shown by a subscriber now, or within GRACE_MS. `seen` (topic → last time shown) is kept by the
 *  caller and updated here; a new subscriber counts as shown at once. */
export function wantedTopics(shown: Iterable<string>, seen: Map<string, number>, now: number, graceMs = GRACE_MS): string[] {
  for (const t of shown) seen.set(t, now);
  const out: string[] = [];
  for (const [t, at] of seen) {
    if (now - at <= graceMs) out.push(t);
    else seen.delete(t);
  }
  return out.sort();
}

export function diff(have: Iterable<string>, want: Iterable<string>): { add: string[]; remove: string[] } {
  const h = new Set(have), w = new Set(want);
  return { add: [...w].filter((t) => !h.has(t)).sort(), remove: [...h].filter((t) => !w.has(t)).sort() };
}

// ---------------------------------------------------------------- leader: the other windows' wants

export class Followers {
  private wants = new Map<string, { topics: Set<string>; at: number }>();

  /** A window's wants; returns the topics it did not want before (the leader sends it their snapshots from its store). */
  set(win: string, topics: string[], now: number): string[] {
    const prev = this.wants.get(win)?.topics ?? new Set<string>();
    const next = new Set(topics.filter(validTopic).slice(0, MAX_TOPICS));
    if (next.size) this.wants.set(win, { topics: next, at: now });
    else this.wants.delete(win);
    return [...next].filter((t) => !prev.has(t));
  }
  drop(win: string) { this.wants.delete(win); }
  windows(now: number): number { this.expire(now); return this.wants.size; }
  union(now: number): Set<string> {
    this.expire(now);
    const out = new Set<string>();
    for (const w of this.wants.values()) for (const t of w.topics) out.add(t);
    return out;
  }
  private expire(now: number) {
    for (const [win, w] of this.wants) if (now - w.at > WANT_TTL_MS) this.wants.delete(win);
  }
}

/** The leader's stream subscription: what it must ask the worker for, capped at the per-connection limit (the first topics in
 *  sorted order win; the rest stay on polling). */
export function streamTopics(own: Iterable<string>, others: Iterable<string>, cap = MAX_TOPICS): string[] {
  return [...new Set([...own, ...others])].filter(validTopic).sort().slice(0, cap);
}

// ---------------------------------------------------------------- between windows (BroadcastChannel CHANNEL)

export type PeerMsg =
  /** follower → leader: the topics this window wants (on change, on a new leader, every WANT_EVERY_MS); [] withdraws. */
  | { k: "want"; from: string; topics: string[] }
  /** follower → leader: a gap on this topic; send me its snapshot. */
  | { k: "resync"; from: string; topic: string }
  /** follower → leader: this window is closing. */
  | { k: "bye"; from: string }
  /** leader → all: who leads and whether its stream is up (on change, every worker heartbeat, every message batch). */
  | { k: "lead"; from: string; live: boolean; conn: string | null }
  /** leader → all (or one window, `to`): a worker message, relayed as is. */
  | { k: "m"; from: string; m: ServerMsg; to?: string };

export function isPeerMsg(x: unknown): x is PeerMsg {
  const m = x as PeerMsg;
  return !!m && typeof m === "object" && typeof (m as any).k === "string" && typeof (m as any).from === "string";
}

/** A follower's view of its leader: alive while heard within LEADER_SILENT_MS and its stream is up. */
export class LeaderWatch {
  id: string | null = null;
  live = false;
  heard = -Infinity;
  /** Returns true when this is a leader the window had not heard before (it must re-send its wants). */
  hear(m: Extract<PeerMsg, { k: "lead" }>, now: number): boolean {
    const fresh = m.from !== this.id || now - this.heard > LEADER_SILENT_MS;
    this.id = m.from;
    this.live = m.live;
    this.heard = now;
    return fresh;
  }
  trusted(now: number): boolean { return this.live && now - this.heard <= LEADER_SILENT_MS; }
}
