// One window asks the worker for the running quotes, the others get its ticks (quotestream.ts). This file holds the decisions,
// without DOM, timers or channel: who polls, for which securities, what goes on the channel. Tests: tests/quoteshare.test.ts.
//
// Roles. "solo": no sharing here (no Web Locks or no BroadcastChannel): the window polls for itself, as before. "leader": the
// window holding the lock; it polls the union of its own wants and the followers' live wants and broadcasts every tick.
// "follower": every other window; it says what it wants and polls only when the leader has been silent past the deadline.
// The election itself is the Web Lock (quotestream.ts): lead() when the lock is granted, resign() when the window gives it up.
// Only a visible window holds the lock: a hidden leader resigns and the next visible window waiting for the lock takes over.
//
// Messages (channel "pbb-quotes"):
//   want  follower → leader   the securities this window has on screen. Sent when the set changes, when a new leader shows
//                             up or a silent one is heard again, and again every WANT_EVERY_MS; the leader forgets a window's wants WANT_TTL_MS after its
//                             last message (a closed or frozen window). An empty list withdraws them at once.
//   lead  leader → all        "I am the leader": on taking the lock and every LEAD_EVERY_MS.
//   tick  leader → all        the ticks of one answer of the worker. Also a sign of life.
// A follower that hears neither lead nor tick for LEADER_DEAD_MS polls for itself until one arrives again.
import { newer, type Tick } from "./quotetick";

export const CHANNEL = "pbb-quotes";
export const LOCK = "pbb-quotes-leader";
/** A follower repeats its wants this often; the leader drops them after the TTL (three missed repeats). */
export const WANT_EVERY_MS = 10_000;
export const WANT_TTL_MS = 30_000;
/** The leader's sign of life, and how long a follower waits for one before it polls for itself (four missed). */
export const LEAD_EVERY_MS = 5_000;
export const LEADER_DEAD_MS = 20_000;
/** A window that becomes visible again gives the leader this long before it polls for itself. */
export const WAKE_GRACE_MS = 3_000;
const MAX_WANTS = 200;

export type Role = "solo" | "follower" | "leader";
export type ShareMsg =
  | { k: "want"; from: string; secs: string[] }
  | { k: "lead"; from: string }
  | { k: "tick"; from: string; ticks: Tick[] };

/** What a received message asks of the window: ticks to show (follower), securities a follower newly wants (leader). */
export interface Received { ticks: Tick[]; fresh: string[] }

const uniq = (secs: readonly string[]): string[] => [...new Set(secs)].sort();
const cleanSecs = (x: unknown): string[] =>
  Array.isArray(x) ? uniq(x.filter((s): s is string => typeof s === "string" && s.length > 0 && s.length <= 64)).slice(0, MAX_WANTS) : [];
const num = (x: unknown): number | null => (typeof x === "number" && Number.isFinite(x) ? x : null);
const str = (x: unknown): string | null => (typeof x === "string" ? x : null);

/** A tick as it came over the channel, checked field by field; `at` is when this window received it. null: not a tick. */
export function cleanTick(x: unknown, at: number): Tick | null {
  if (!x || typeof x !== "object") return null;
  const t = x as Record<string, unknown>;
  const last = num(t.last);
  if (typeof t.sec !== "string" || !t.sec || t.sec.length > 64 || last === null) return null;
  return { sec: t.sec, last, chg: num(t.chg), pct: num(t.pct), open: num(t.open), high: num(t.high), low: num(t.low), vol: num(t.vol),
           date: str(t.date), time: str(t.time), ingested: str(t.ingested), source: str(t.source), currency: str(t.currency), at };
}

/** Whether tick `t` may replace `prev`: not of an earlier day and, on the same day, not of an earlier source time (else an
 *  earlier ingestion). Equal or unknown times: yes. */
export function supersedes(t: Tick, prev: Tick | null | undefined): boolean {
  if (!prev) return true;
  if (!newer(t.date, prev.date)) return false;
  if (t.date && prev.date && t.date.slice(0, 10) > prev.date.slice(0, 10)) return true;
  for (const k of ["time", "ingested"] as const) {
    const a = Date.parse(t[k] ?? ""), b = Date.parse(prev[k] ?? "");
    if (Number.isFinite(a) && Number.isFinite(b) && a !== b) return a > b;
  }
  return true;
}

export class QuoteShare {
  role: Role;
  private own: string[] = [];
  private sentKey: string | null = null;
  private sentAt = -Infinity;
  private readonly theirs = new Map<string, { secs: string[]; at: number }>();
  private leader: string | null = null;
  private heard: number;
  private beatAt = -Infinity;
  readonly id: string;
  private readonly send: (m: ShareMsg) => void;

  /** `shared`: this window has the lock and the channel; false makes it "solo" for good. */
  constructor(id: string, send: (m: ShareMsg) => void, shared: boolean, now: number) {
    this.id = id;
    this.send = send;
    this.role = shared ? "follower" : "solo";
    this.heard = now;
  }

  /** The securities this window has on screen now (none while it is hidden). A follower tells the leader when they change. */
  setWants(secs: readonly string[], now: number) {
    this.own = uniq(secs).slice(0, MAX_WANTS);
    if (this.role === "follower" && this.own.join("\n") !== this.sentKey) this.sendWants(now);
  }

  /** The lock was granted: this window is the leader. Followers answer the announcement with their wants. */
  lead(now: number) {
    if (this.role === "solo") return;
    this.role = "leader";
    this.theirs.clear();
    this.leader = this.id;
    this.announce(now);
  }

  /** This window gave the lock up (it is hidden): a follower again, waiting for the next leader. */
  resign(now: number) {
    if (this.role !== "leader") return;
    this.role = "follower";
    this.theirs.clear();
    this.leader = null;
    this.sentKey = null;
    this.heard = now;
  }

  /** Sharing does not work here after all (the lock request failed): poll alone from now on. */
  alone() {
    this.role = "solo";
    this.theirs.clear();
  }

  /** The window is visible again: an old silence counts only WAKE_GRACE_MS from now. */
  wake(now: number) {
    this.heard = Math.max(this.heard, now - LEADER_DEAD_MS + WAKE_GRACE_MS);
  }

  /** Call every LEAD_EVERY_MS or so: the leader's sign of life and forgotten wants, the follower's repeated wants. */
  beat(now: number) {
    if (this.role === "leader") {
      for (const [id, w] of this.theirs) if (now - w.at >= WANT_TTL_MS) this.theirs.delete(id);
      if (now - this.beatAt >= LEAD_EVERY_MS) this.announce(now);
    } else if (this.role === "follower" && this.own.length && now - this.sentAt >= WANT_EVERY_MS) {
      this.sendWants(now);
    }
  }

  /** A message from the channel. Anything malformed, from this window or not meant for its role is ignored. */
  receive(raw: unknown, now: number): Received {
    const out: Received = { ticks: [], fresh: [] };
    const m = raw as { k?: unknown; from?: unknown; secs?: unknown; ticks?: unknown } | null;
    if (this.role === "solo" || !m || typeof m !== "object" || typeof m.from !== "string" || !m.from || m.from === this.id) return out;
    if (m.k === "want") {
      if (this.role !== "leader") return out;
      const secs = cleanSecs(m.secs);
      const had = this.theirs.get(m.from);
      const known = new Set(had && now - had.at < WANT_TTL_MS ? had.secs : []);
      if (secs.length) this.theirs.set(m.from, { secs, at: now });
      else this.theirs.delete(m.from);
      out.fresh = secs.filter((s) => !known.has(s));
    } else if (m.k === "lead" || m.k === "tick") {
      if (this.role !== "follower") return out; // the lock says who leads; another window's claim changes nothing here
      const back = this.fallen(now); // it was silent long enough to have forgotten this window's wants
      this.heard = now;
      if (m.from !== this.leader || back) {
        this.leader = m.from;
        this.sendWants(now);
      }
      if (m.k === "tick" && Array.isArray(m.ticks)) {
        for (const x of m.ticks.slice(0, 500)) {
          const t = cleanTick(x, now);
          if (t) out.ticks.push(t);
        }
      }
    }
    return out;
  }

  /** The leader answered by the worker: every window gets the ticks. */
  ticked(ticks: readonly Tick[], now: number) {
    if (this.role !== "leader" || !ticks.length) return;
    this.beatAt = now;
    this.send({ k: "tick", from: this.id, ticks: [...ticks] });
  }

  /** A follower whose leader has been silent past the deadline: it polls for itself until the leader is heard again. */
  fallen(now: number): boolean {
    return this.role === "follower" && now - this.heard > LEADER_DEAD_MS;
  }

  /** Whether this window asks the worker itself now. */
  polls(now: number): boolean {
    return this.role !== "follower" || this.fallen(now);
  }

  /** What to ask for: the leader, its own wants and every follower's live ones; any other window, its own. */
  toPoll(now: number): string[] {
    if (this.role !== "leader") return [...this.own];
    const all = new Set(this.own);
    for (const w of this.theirs.values()) if (now - w.at < WANT_TTL_MS) for (const s of w.secs) all.add(s);
    return [...all];
  }

  private announce(now: number) {
    this.beatAt = now;
    this.send({ k: "lead", from: this.id });
  }

  private sendWants(now: number) {
    this.sentKey = this.own.join("\n");
    this.sentAt = now;
    this.send({ k: "want", from: this.id, secs: [...this.own] });
  }
}
