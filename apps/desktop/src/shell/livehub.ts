// The push channel worker → UI (PL-3, docs/push.md): subscribe(topic, fn, visible) and get a snapshot, then every change,
// the moment the worker has it — over ONE connection for the whole app.
//
// Every window (main, detached panels, Launchpad components) is its own script context with its own copy of this file. The
// window holding the Web Lock "pbb-live-leader" is the leader: it alone holds the stream (GET /api/push/stream, NDJSON), edits
// its topics with POST /api/push/subs, and relays every worker message over the BroadcastChannel "pbb-live"; the others are
// followers that say what they want and apply the relayed messages to their own store (same seq rules, so a message lost on
// the channel is a gap like any other and is repaired with a snapshot from the leader's store). The lock is released when the
// leader window closes or crashes and the next window waiting for it takes over and reconnects. Without Web Locks or
// BroadcastChannel each window connects by itself (the worker caps connections; past the cap a window stays on polling).
//
// A hidden window may lead: reading the stream is driven by the network, not by (throttled) timers, and the leader is heard
// on every worker heartbeat. Topics nobody shows are unsubscribed GRACE_MS later. Nothing is wanted for IDLE_CLOSE_MS: the
// stream is closed. Reconnects back off (1 s → 30 s, jittered), honour the worker's Retry-After and wait while api.ts's link
// health is "down".
//
// Consumers must keep working without it: isLive(topic) says whether this window gets the topic pushed right now, and
// onLive(fn) when that may have changed; when it is false they poll as before (quotelive.ts is the pattern).
import { API_BASE, ApiError, linkHealth, onLinkHealth, post } from "../api";
import {
  backoff, CHANNEL, diff, Followers, GRACE_MS, IDLE_CLOSE_MS, isPeerMsg, LeaderWatch, LineSplitter, LOCK, parseMsg, silentDeadline,
  streamTopics, TopicStore, validTopic, wantedTopics, WANT_EVERY_MS,
  type PeerMsg, type ServerMsg, type Update,
} from "./livehub-core";

export type { Update } from "./livehub-core";

const FLUSH_MS = 250;
const TICK_MS = 2000;
const QUERY_MAX = 2000; // characters of initial topics in the stream URL; the rest goes through POST /api/push/subs

interface Sub { topic: string; fn: (u: Update) => void; visible: () => boolean }
interface Conn { ctrl: AbortController; id: string | null; key: string; topics: Set<string>; hbMs: number; lastByte: number }

const me = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
const subs = new Set<Sub>();
const store = new TopicStore();
const seen = new Map<string, number>();
const refused = new Set<string>();
const followers = new Followers();
const leader = new LeaderWatch();
const liveFns = new Set<(live: boolean) => void>();

let role: "idle" | "solo" | "leader" | "follower" = "idle";
let ch: BroadcastChannel | null = null;
let wanted: string[] = [];
let lastWantSent = 0;
let sentWants = "";
let live = false;
let conn: Conn | null = null;
let connecting = false;
let failures = 0;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let idleSince = 0;
let editing = false;
let editAgain = false;
let soon: ReturnType<typeof setTimeout> | null = null;
/** Follower: when each topic was first announced to the leader (its snapshot is on the way; a delta before it is no gap). */
const announced = new Map<string, number>();
const ANNOUNCE_MS = 3000;

/** Follow `topic`: `fn` gets its whole state on the snapshot and after every change (`changed` names the fields). `visible`
 *  says whether the element showing it is on screen; topics nobody shows are dropped after a grace period. Returns the
 *  unsubscribe function. The current state, when this window has one, comes at once. */
export function subscribe(topic: string, fn: (u: Update) => void, visible: () => boolean = () => true): () => void {
  if (!validTopic(topic)) { console.warn(`livehub: invalid topic ${topic}`); return () => {}; }
  const sub: Sub = { topic, fn, visible };
  subs.add(sub);
  seen.set(topic, Date.now());
  engage();
  const st = store.get(topic);
  if (st) queueMicrotask(() => { if (subs.has(sub)) call(sub, { topic, data: st.data, changed: Object.keys(st.data), snapshot: true, seq: st.seq }); });
  reconcileSoon();
  return () => { subs.delete(sub); reconcileSoon(); };
}

/** True while this window receives `topic` by push (connected, synced, not refused): its consumer need not poll it. */
export const isLive = (topic: string): boolean => live && !refused.has(topic) && store.synced(topic);
/** Called when the connection state changes (consumers re-check isLive and resume or stop polling). */
export function onLive(fn: (live: boolean) => void): () => void { liveFns.add(fn); return () => liveFns.delete(fn); }
export function liveStatus() {
  return { role, live, conn: conn?.id ?? leader.id, wanted: [...wanted], synced: store.topics().length, failures, refused: [...refused] };
}

function call(sub: Sub, u: Update) { try { sub.fn(u); } catch (e) { console.error(e); } }

function setLive(v: boolean) {
  if (v === live) return;
  live = v;
  for (const fn of [...liveFns]) { try { fn(v); } catch (e) { console.error(e); } }
}

// ---------------------------------------------------------------- roles

function engage() {
  if (role !== "idle") return;
  let channel: BroadcastChannel | null = null;
  try {
    if (typeof BroadcastChannel !== "undefined" && typeof navigator !== "undefined" && typeof navigator.locks?.request === "function") channel = new BroadcastChannel(CHANNEL);
  } catch { channel = null; }
  setInterval(tick, TICK_MS);
  setInterval(watchdog, 5000);
  if (typeof document !== "undefined") document.addEventListener("visibilitychange", () => reconcileSoon());
  onLinkHealth((h) => { if (h !== "down" && retryTimer && !conn) { clearTimeout(retryTimer); retryTimer = null; failures = Math.min(failures, 1); reconcile(); } });
  if (!channel) { role = "solo"; return; }
  ch = channel;
  role = "follower";
  ch.onmessage = (e) => { if (isPeerMsg(e.data)) onPeer(e.data); };
  if (typeof window !== "undefined") window.addEventListener("pagehide", () => { if (role === "follower") say({ k: "bye", from: me }); });
  navigator.locks.request(LOCK, () => new Promise<void>(() => {
    // granted: this window leads until it closes (the promise never resolves; the lock goes with the window)
    role = "leader";
    store.reset();
    setLive(false);
    say({ k: "lead", from: me, live: false, conn: null });
    reconcile();
  })).catch(() => { if (role === "follower") { role = "solo"; ch?.close(); ch = null; reconcile(); } });
}

const leads = () => role === "leader" || role === "solo";
const say = (m: PeerMsg) => { try { ch?.postMessage(m); } catch { /* channel closed */ } };

function onPeer(m: PeerMsg) {
  const now = Date.now();
  if (m.k === "lead") {
    if (role !== "follower") return;
    const fresh = leader.hear(m, now);
    if (!m.live) store.reset();
    if (fresh) sendWants(true);
    setLive(leader.trusted(now));
    return;
  }
  if (m.k === "m") {
    if (role !== "follower" || (m.to && m.to !== me)) return;
    if ("topic" in m.m && !seen.has(m.m.topic)) return; // not something this window follows
    leader.heard = now;
    deliver(m.m);
    return;
  }
  if (!leads()) return;
  if (m.k === "want") {
    say({ k: "lead", from: me, live, conn: conn?.id ?? null }); // the window learns who leads and whether it is live now
    for (const t of followers.set(m.from, m.topics, now)) { // new for that window: what this store has goes out at once
      const st = store.get(t);
      if (st) say({ k: "m", from: me, to: m.from, m: { t: "snap", topic: t, seq: st.seq, data: st.data } });
    }
    reconcileSoon();
  } else if (m.k === "resync") {
    const st = store.get(m.topic);
    if (st) say({ k: "m", from: me, to: m.from, m: { t: "snap", topic: m.topic, seq: st.seq, data: st.data } });
    else void edit({ resync: [m.topic] });
  } else if (m.k === "bye") {
    followers.drop(m.from);
    reconcileSoon();
  }
}

/** Apply a worker message to this window's store and call its subscribers; a gap asks for a snapshot (once per gap). */
function deliver(m: ServerMsg) {
  const r = store.apply(m);
  if (!r) return;
  if (r.kind === "update") {
    for (const s of [...subs]) if (s.topic === r.update.topic) call(s, r.update);
  } else if (r.kind === "gap" && r.first) {
    if (leads()) void edit({ resync: [r.topic] });
    else if (Date.now() - (announced.get(r.topic) ?? -Infinity) > ANNOUNCE_MS) say({ k: "resync", from: me, topic: r.topic });
    else store.forget(r.topic); // just asked for: the leader's snapshot is on its way, a relayed delta before it is no gap
  }
}

// ---------------------------------------------------------------- wants

function shown(): string[] {
  const hidden = typeof document !== "undefined" && document.visibilityState === "hidden";
  return hidden ? [] : [...new Set([...subs].filter((s) => { try { return s.visible(); } catch { return false; } }).map((s) => s.topic))];
}

function tick() {
  const now = Date.now();
  wanted = wantedTopics(shown(), seen, now, GRACE_MS); // a subscriber hidden past the grace no longer counts
  if (role === "follower") {
    sendWants(now - lastWantSent >= WANT_EVERY_MS);
    setLive(leader.trusted(now));
  } else if (leads()) reconcile();
}

function sendWants(force: boolean) {
  const key = wanted.join(",");
  if (!force && key === sentWants) return;
  sentWants = key;
  lastWantSent = Date.now();
  for (const t of wanted) if (!announced.has(t)) announced.set(t, lastWantSent);
  for (const t of announced.keys()) if (!wanted.includes(t)) announced.delete(t);
  say({ k: "want", from: me, topics: wanted });
}

function reconcileSoon() {
  if (soon) return;
  soon = setTimeout(() => { soon = null; tick(); }, 50);
}

// ---------------------------------------------------------------- leader: the stream

function desired(now: number): string[] { return streamTopics(wanted, followers.union(now)); }

function reconcile() {
  if (!leads()) return;
  const now = Date.now();
  const want = desired(now);
  if (!want.length) {
    if (!idleSince) idleSince = now;
    if (conn && now - idleSince >= IDLE_CLOSE_MS) conn.ctrl.abort(); // nobody wants anything: no idle stream
    if (conn?.id && conn.topics.size) void edit({});
    return;
  }
  idleSince = 0;
  if (!conn) { if (!connecting && !retryTimer) void connect(want); return; }
  if (conn.id) void edit({});
}

/** Bring the stream's topics in line with what is wanted (one POST at a time), plus explicit resyncs. */
async function edit(extra: { resync?: string[] }) {
  const c = conn;
  if (!c?.id) return;
  if (editing) { editAgain = true; return; }
  const d = diff(c.topics, desired(Date.now()));
  if (!d.add.length && !d.remove.length && !extra.resync?.length) return;
  editing = true;
  try {
    const out = await post<{ added: string[]; removed: string[]; refused: { topic: string; reason: string }[] }>(
      "/api/push/subs", { conn: c.id, key: c.key, add: d.add, remove: d.remove, resync: extra.resync ?? [] }, {}, { timeoutMs: 10_000 });
    if (conn !== c) return;
    for (const t of out.added ?? []) { c.topics.add(t); refused.delete(t); }
    for (const t of out.removed ?? []) { c.topics.delete(t); store.forget(t); }
    for (const r of out.refused ?? []) refused.add(r.topic);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404 && conn === c) c.ctrl.abort(); // the worker forgot this connection: start over
  } finally {
    editing = false;
    if (editAgain) { editAgain = false; void edit({}); }
  }
}

async function connect(topics: string[]) {
  connecting = true;
  const c: Conn = { ctrl: new AbortController(), id: null, key: "", topics: new Set(), hbMs: 15_000, lastByte: Date.now() };
  conn = c;
  let first: string[] = [];
  let len = 0;
  for (const t of topics) { if ((len += t.length + 1) > QUERY_MAX) break; first.push(t); }
  let retryAfterMs = 0;
  try {
    const url = `${API_BASE}/api/push/stream?topics=${encodeURIComponent(first.join(","))}&flush=${FLUSH_MS}`;
    const res = await fetch(url, { signal: c.ctrl.signal, cache: "no-store" });
    if (!res.ok || !res.body) {
      const body = await res.json().catch(() => null);
      retryAfterMs = (Number(body?.retry_after) || 0) * 1000;
      throw new Error(`push ${res.status}`);
    }
    connecting = false;
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    const lines = new LineSplitter();
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      c.lastByte = Date.now();
      for (const line of lines.push(dec.decode(value, { stream: true }))) {
        const m = parseMsg(line);
        if (m) onServer(c, m);
      }
    }
  } catch { /* refused, unreachable, aborted or cut: reconnect below */ }
  connecting = false;
  if (conn === c) closed(c, retryAfterMs);
}

function onServer(c: Conn, m: ServerMsg) {
  if (conn !== c) return;
  if (m.t === "hello") {
    c.id = m.conn;
    c.key = m.key;
    c.hbMs = m.hb_ms || 15_000;
    c.topics = new Set(m.topics);
    for (const r of m.refused ?? []) refused.add(r.topic);
    failures = 0;
    store.reset();
    setLive(true);
    say({ k: "lead", from: me, live: true, conn: c.id });
    void edit({});
    return;
  }
  if (m.t === "hb") { say({ k: "lead", from: me, live: true, conn: c.id }); return; }
  if (m.t === "bye") return; // the worker is stopping: the stream ends next, then we reconnect
  deliver(m);
  if (ch) say({ k: "m", from: me, m });
}

function closed(c: Conn, retryAfterMs: number) {
  conn = null;
  store.reset();
  refused.clear();
  setLive(false);
  say({ k: "lead", from: me, live: false, conn: null });
  if (c.ctrl.signal.aborted && !desired(Date.now()).length) { failures = 0; return; } // closed on purpose: idle
  failures++;
  const wait = backoff(failures, Math.random, retryAfterMs);
  retryTimer = setTimeout(function retry() {
    retryTimer = null;
    if (linkHealth().state === "down" && failures < 8) { failures++; retryTimer = setTimeout(retry, backoff(failures)); return; } // api.ts calls us back when it recovers
    reconcile();
  }, wait);
}

function watchdog() {
  const c = conn;
  if (c?.id && Date.now() - c.lastByte > silentDeadline(c.hbMs)) c.ctrl.abort(); // no byte, not even a heartbeat: dead peer
}
