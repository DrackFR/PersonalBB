# Push channel worker → UI (PL-3)

A general channel on which the worker pushes state to the UI: a client follows *topics*, gets a **snapshot** of each,
then **deltas** (only the fields that changed), conflated to what a screen can show. One connection serves the whole
app. Today's producers are the worker clock (`sys:clock`) and the running quotes (`quote:<id>`); MetaTrader 5 and paid
feeds (deferred) become one more topic family each.

Code:

| Where | What |
|---|---|
| `sidecar/src/personalbb_worker/pushhub.py` | pure state: topics, seq, snapshot/delta, conflation, expiry, caps (fake-clock tests) |
| `sidecar/src/personalbb_worker/pushserver.py` | the `Broadcaster` (one thread owns every push socket) and the three routes |
| `sidecar/src/personalbb_worker/pushproducers.py` | `OnDemand` polling loops: `sys:clock`, `quote:<id>` |
| `sidecar/src/personalbb_worker/admission.py` | `detach()`; the push routes are on the fast lane |
| `apps/desktop/src/shell/livehub-core.ts` | client rules without DOM: line splitter, store with gap detection, back-off, grace, leader merge |
| `apps/desktop/src/shell/livehub.ts` | `subscribe(topic, fn, visible)`, `isLive`, `onLive`; leader election and fan-out between windows |
| `apps/desktop/src/shell/quotelive.ts` | consumer pattern "push when connected, poll otherwise" for the running quote |
| tests | `sidecar/tests/test_pushhub.py`, `test_push_http.py`; `apps/desktop/tests/livehub.test.ts` |
| measurements | `scripts/loadtest_push.py` (its own fixtures worker on 18140-18159) |

## Transport: NDJSON over one long-lived HTTP response

`GET /api/push/stream` answers `application/x-ndjson`, HTTP/1.0 style (no Content-Length; the body ends when the
socket closes), exactly like the ASK streams that `apiStream` already reads. Chosen over SSE / `EventSource` because:

- **No CSP change.** `fetch` to `http://127.0.0.1:18100` is already allowed by `connect-src` (`EventSource` would
  be too; a WebSocket would need `ws:` and a handshake implementation in the stdlib server).
- **Reconnection is ours.** `EventSource` reconnects by itself every ~3 s with no back-off, no Retry-After, and no
  tie to the link health; with several windows that is a reconnect storm against a busy or restarting worker. With
  `fetch` + `AbortController` the leader decides when to reconnect, and a dead-peer watchdog aborts a silent stream.
- **Subscriptions change without reconnecting** anyway through a companion POST (below), so the one thing SSE gives
  for free (`Last-Event-ID` replay) does not apply: after a reconnect every topic restarts from a snapshot.
- The same line parser as `apiStream`; it works in node tests, through the Vite dev proxy (seen: chunks arrive as
  they are written) and in Chromium (seen in a browser tab; the WebView2 window itself was not tested).

Browsers keep at most 6 HTTP/1.1 connections per host **per profile, shared by every window** (WebView2 windows of
the app share one profile). A stream per window would eat that pool and stall every other request of the app: the
second reason, after the worker's threads, for one stream per app.

## Protocol (v1)

### Requests

| Request | Lane | Body / query | Answer |
|---|---|---|---|
| `GET /api/push/stream?topics=a,b&flush=250` | fast (only to hand the socket over) | `topics` to follow at once, `flush` ms 50–5000 (default 250) | the stream; 503 + Retry-After 10 when the connection cap is reached |
| `POST /api/push/subs` | fast | `{conn, key, add?: [...], remove?: [...], resync?: [...]}` | `{ok, added, refused: [{topic, reason}], removed, resynced, topics}`; 404 `{gone: true}` for an unknown connection or wrong key |
| `GET /api/push/status` | fast | — | hub (topics per family, published, conflated, expired), broadcaster (connections, queues, limits), producers |

`conn` and `key` come in the stream's first line. The key is a random secret that only the stream's reader has; a
POST with another key is refused as if the connection did not exist.

### Messages (one JSON object per line)

| `t` | Fields | Meaning |
|---|---|---|
| `hello` | `v`, `conn`, `key`, `flush_ms`, `hb_ms`, `max_topics`, `topics` (accepted), `refused` | first line of every stream |
| `snap` | `topic`, `seq`, `data` | the topic's whole state |
| `delta` | `topic`, `seq`, `prev`, `data` (changed fields), `del` (removed fields, optional) | apply onto state `prev` |
| `gone` | `topic`, `reason` | the topic no longer exists (a producer dropped it); it is unfollowed |
| `hb` | `ts` (worker epoch ms) | heartbeat after `hb_ms` without any other line |
| `bye` | `reason` (`shutdown`) | the worker is stopping; the socket closes next |

Refusal reasons: `invalid` (topic syntax), `unknown` (no producer family of that name), `limit` (topics per
connection), `full` (the hub holds `max_topics`).

Topic syntax: `family` or `family:key`, family `[a-z][a-z0-9_]{0,23}`, key `[A-Za-z0-9._\-=^:]{1,64}`.
Families today: `sys` (`sys:clock`), `quote` (`quote:<id>`, the upper-case id `/api/quotes` takes).

### Sequence and gap rules

- Each topic has one `seq` in the worker, +1 on every publish that changes something (a publish equal to the state
  is a no-op). It restarts at 1 when the worker restarts.
- A connection gets a `snap` for every topic first (as soon as the topic has state), then `delta`s. A delta carries
  `prev`, the seq of the state it applies onto. Conflation makes seq jump (`prev` 4, `seq` 9): not a gap.
- A client whose seq for the topic is not `prev`, or that has no snapshot yet, has a **gap**: it does not apply the
  delta, marks the topic out of sync, ignores further deltas, and asks once for a snapshot (`resync`). It never
  continues past a gap. The worker never skips a delta on a live connection (a slow connection is conflated harder,
  and dropped when it stops reading); gaps happen between windows (a message lost on the BroadcastChannel, a
  follower that joined mid-stream) and are repaired the same way.
- After a reconnect every topic starts again from a snapshot (the client resets its store).

### Flush interval and conflation

Per connection, at most one flush per `flush_ms` (default **250 ms**). Between flushes a publish only overwrites
pending fields, so a field that changes 50 times in 250 ms is sent once, with its last value. 250 ms because: it is
well under the ~100–300 ms at which a change on screen feels late for a number (a quote is read, not animated); a
tick table repainted 4 times a second is already more than the eye follows; and the measured cost (below) of 400
deltas/s per connection is small. Nothing in a research terminal needs 60 Hz.

An idle connection's first change is sent at once after a **10 ms linger** (so the rest of a producer's burst —
200 topics published in a loop — goes in the same flush). Measured: without the linger, a 200-topic round arrived
over two flushes (p50 266 ms) and cost twice the CPU; with it, p50 17–33 ms. On Windows a 10 ms timer sleeps about
15.6 ms (the system timer), so one change on an idle connection takes ~15 ms publish → client.

### Heartbeats and dead peers

- Worker → client: an `hb` line after `hb_ms` (15 s) without another line. The client treats a stream that has sent
  nothing (not even a heartbeat) for `2.5 × hb_ms + 5 s` (42.5 s) as dead, aborts it and reconnects.
- Client → worker: a push client never writes after its request, so the broadcaster sees the socket readable only
  when the client closed it (or reset it): the connection is released at once. A client that is still connected but
  stops reading is caught by the queue limits below.

### Limits (defaults; environment variables read when the server starts)

| Limit | Default | Variable | When reached |
|---|---|---|---|
| push connections per worker | 32 | `PERSONALBB_PUSH_CONNS` | 503 + Retry-After 10 (`lane: "push"`) |
| topics per connection | 512 | `PERSONALBB_PUSH_TOPICS` | topic refused `limit` |
| topics in the hub | 4096 | — (`pushhub.MAX_TOPICS`) | new topic refused `full` / publish returns None; idle ones expire first |
| state of one topic | 16 KB of JSON | — (`MAX_PAYLOAD`) | the publish raises `Refused` |
| bytes queued for one connection | 2 MB | `PERSONALBB_PUSH_QUEUE_KB` | dropped (`dropped_slow`) |
| no new messages serialised while queued > | 256 KB | — (`LOW_WATER`) | the hub keeps conflating instead |
| no byte accepted by the client while queued | 30 s | `PERSONALBB_PUSH_STALL_S` | dropped (`dropped_stalled`) |
| heartbeat | 15 s | `PERSONALBB_PUSH_HEARTBEAT_S` | — |
| unfollowed, unpublished topic kept | 120 s | — (`TOPIC_TTL`) | expired |
| quote refresh | 15 s | `PERSONALBB_PUSH_QUOTES_S` | — |

Memory per connection is bounded twice: pending state is at most its topics × their fields (conflation), and the
serialised queue is at most `LOW_WATER` + one batch of 64 topics before the 2 MB cap drops it.

## How a connection avoids holding a lane thread

The stream GET is classified to the **fast lane** (`admission.FAST_PATHS`). Its handler (`pushserver.Attach.take`)
reserves a place under the connection cap, writes the response headers, calls `admission.detach()` and gives the
socket to the server's `Broadcaster`. `detach()` marks the request so the lane thread returns **without closing the
socket** (`Intake._work` skips its discard) — the only change to the lane machinery. The broadcaster thread
(`push-broadcast`, started with the first push connection, joined by `Server.server_close`) owns every push socket:
non-blocking sends through one `selectors` selector, a wake socketpair the hub pokes when an idle connection gets
something, the flush deadlines and heartbeats as the select timeout. The lane thread is busy for about a
millisecond per connection; 50 idle push connections cost 50 sockets and one thread (`test_push_http`: no other
thread is created, every lane is idle, `/api/health` answers at once).

Shutdown: `server_close` → every connection gets `bye`, sockets are closed, the thread ends.

## Producers

```python
from personalbb_worker.pushhub import HUB
HUB.register("book", on_change=lambda fam: ...)     # once; on_change runs when the followed set of the family changes
HUB.publish("book:BTC-USD", {"bid": 1.0, "ask": 1.1})  # any thread; merge (replace=True: whole state, missing = deleted)
HUB.wanted("book")                                   # what someone follows now
HUB.drop("job:abc", "ended")                         # followers get {"t": "gone"}
```

For a source that must be polled, `pushproducers.OnDemand(HUB, family, round_fn, cadence)` runs a thread
`push-<family>` only while the family has followers, calls `round_fn(topics)` for all of them every `cadence`
seconds and at once for a topic that was just followed. A streaming source (MT5) instead publishes from its own
reader thread and uses `on_change` to (un)subscribe upstream.

**Quotes.** `quote:<id>` refreshes the followed ids every 15 s through `quotes.row`, the same function, `ROW_TTL`
memo (20 s) and `net.py` throttles as `GET /api/quotes`: an id reaches its provider at most once per `ROW_TTL`
whatever the number of windows or connections, i.e. never more than today's polling, and the loop and its threads do
not exist when nobody follows a quote. A quote therefore reaches the panels the moment the worker has a new row
(instead of on their next 15 s poll), and the worker's data is at most `ROW_TTL` + 15 s old, as before. In fixtures
mode quotes have no prices: the row is the route's error row, as `/api/quotes` answers there.

## How a panel subscribes

```ts
import { subscribe, isLive, onLive } from "../shell/livehub";
const off = subscribe("quote:PETR4", (u) => paint(u.data, u.changed), () => el.isConnected && onScreen(el));
// u.snapshot: whole state; else u.changed lists the changed (and deleted) fields. Applying them to the DOM is the panel's job.
off(); // on teardown
```

- One connection for the app: the window holding the Web Lock `pbb-live-leader` reads the stream and relays every
  message on the BroadcastChannel `pbb-live`; followers send their wanted topics (`want`, on change and every 10 s;
  forgotten 35 s after the last), apply relayed messages to their own store with the same seq rules, and ask the
  leader for a snapshot on a gap (`resync`; the leader answers from its store). When the leader window closes, its
  lock is released and the next window takes over and reconnects. Without Web Locks or BroadcastChannel each window
  connects by itself, within the worker's connection cap.
- Visibility: a topic nobody shows (subscriber's `visible()` false or the document hidden) is unsubscribed 15 s
  later; the worker keeps its state 120 s, so coming back is a snapshot from memory. With nothing wanted for 30 s the
  leader closes the stream.
- Reconnect: back-off 1 s doubling to 30 s with jitter, never sooner than a 503's Retry-After; while api.ts's link
  health is "down" the leader waits and retries as soon as it recovers.

## Fallback: push when connected, poll otherwise

Consumers must work without the channel. `isLive(topic)` is true only while the stream is up and the topic is
synced; `onLive(fn)` signals changes. A consumer keeps its poll and skips what `isLive` covers. `quotelive.ts` is the
pattern: `liveQuotes(onTick)` with `want(secs)`, `covers(sec)`.

### Wiring the running quote (patch for `shell/quotestream.ts`, BA-3's version)

BA-3 makes one window (the "pbb-quotes" leader) poll `/api/quotes` for all windows and broadcast ticks. The push
channel replaces that leader's poll for the ids it covers; followers are unchanged (they keep receiving BA-3 ticks).

```diff
@@ imports
 import { CHANNEL, LEAD_EVERY_MS, LOCK, QuoteShare, supersedes } from "./quoteshare-core";
+import { liveQuotes } from "./quotelive";
@@ after `let wasFallen = false;`
+// PL-3: ids the worker pushes are not polled; every pushed tick goes the way of a polled one (publish + the followers).
+const live = liveQuotes((t) => { publish(t); share?.ticked([t], Date.now()); }, (up) => { if (!up) void poll(); });
@@ async function poll(only?: string[])
   const all = share.toPoll(now);
-  const secs = only ? all.filter((s) => only.includes(s)) : all;
+  if (!only) live.want(all); // what this window polls for everyone is what it follows by push
+  const secs = (only ? all.filter((s) => only.includes(s)) : all).filter((s) => !live.covers(s));
   if (!secs.length) return;
```

and in `yieldLead()` (the window stops leading): `live.want([]);` before `free()`. Effects: a leader whose stream is
up asks `/api/quotes` only for ids the stream does not cover (refused, not yet synced, or not takeable); the first
round after a disconnect polls everything (`onLive(false)` → `poll()`); in the solo role (no Web Locks) the same code
works per window. The `livehub` leader and the `pbb-quotes` leader may be different windows; the cost is one relay
hop on `pbb-live`.

## Measurements (2026-11-27)

AMD Ryzen 7 7800X3D, Windows 11, Python 3.12, fixtures worker on 18147, `python scripts/loadtest_push.py --seconds 10`
(clients in separate processes, 5 connections each; "bench": 200 topics republished twice a second each; flush
250 ms):

| Connections (each following all 200 topics) | Worker CPU (one core = 100 %) | Process threads | Private memory (before → during) | Deltas / s / connection | Publish → client p50 / p95 / max | Gaps |
|---|---|---|---|---|---|---|
| 0 (nobody follows: no bench or quote thread) | 0.0 % | 29 | 54.9 MB | — | — | — |
| 1 | 0.5 % | 30 | 55.0 → 55.1 MB | 400 | 16.8 / 18.6 / 34 ms | 0 |
| 10 | 2.6 % | 30 | 54.5 → 56.6 MB | 400 | 22.1 / 29.2 / 274 ms | 0 |
| 30 | 9.0 % | 30 | 55.6 → 59.5 MB | 393 | 31.1 / 48.7 / 287 ms | 0 |

Conflation under load (same, every topic republished **20** times a second = 4000 publishes/s, 5x the flush rate):

| Connections | Worker CPU | Deltas / s / connection | Field updates conflated away (whole run) | p50 / p95 / max | Gaps |
|---|---|---|---|---|---|
| 1 | 3.3 % | 775 | 69 562 | 47 / 70 / 83 ms | 0 |
| 10 | 16.3 % | 775 | 618 409 | 50 / 78 / 106 ms | 0 |
| 30 | 54.2 % | 775 | 1 348 608 | 64 / 131 / 189 ms | 0 |

The cost grows with publishes x subscribers (every publish merges into each follower's pending fields): 4000
publishes/s into 30 connections is half a core. Realistic loads are far below (200 quotes refreshed every 15 s; a
book feed of a few topics at a few Hz), and a real app has one connection.

One update on an idle connection (`sys:clock`): p50 15.4 ms (the 10 ms linger rounded up by the Windows timer;
0.2 ms without the linger). Threads: 28 at rest (C13), +1 `push-broadcast` once a push connection was made, +1
`push-<family>` per followed family. Worker killed under a connected client: the stream ended (EOF) 156–188 ms
later; after the restart the client was resnapshotted (seq 1) 16 ms after the worker answered health.

Seen in Chromium tabs on the dev origin (Vite 1447 → worker 18147, `livehub.ts` imported by hand): leader with one
stream through the Vite proxy (snapshot, then deltas; clock latency 8–68 ms); a topic added without reconnecting (same
`conn`, POST `/api/push/subs`); a second tab as follower (live 59 ms after subscribing, one snapshot per topic, still
one worker connection carrying the union of topics); the leader tab closed → the follower took the lock and
reconnected; worker killed → `isLive` false, back-off, worker restarted → reconnected with fresh snapshots (seq 1);
all subscribers gone → topics unsubscribed after the 15 s grace, stream closed after 30 s idle, no reconnect.

## The day the worker runs on another machine

Today everything is loopback and the stream is protected like every route (Host must be loopback, cross-site
requests refused, sign-in gate). Remote means:

- **Authenticate the stream itself.** A bearer token (the session's) on the GET and on `POST /api/push/subs`; the
  `key` per connection stays but is no longer enough. `fetch` can send the header (`EventSource` could not — another
  reason for NDJSON).
- **TLS** (`https:` and the CSP `connect-src` of the remote host); the per-connection key then also stops being
  readable on the path.
- **Client → server liveness.** Over a real network a peer can vanish without a FIN; the stall timeout covers a
  client that does not read, but an idle connection to a dead client lingers until the OS keepalive. Enable
  `SO_KEEPALIVE` (or have the leader POST a ping) and drop after two missed heartbeats.
- **Proxies.** Intermediaries buffer streaming responses; keep `X-Accel-Buffering: no`, `Cache-Control: no-store`,
  and consider chunked HTTP/1.1 if a proxy refuses close-delimited bodies.
- **Classification.** The stream carries what the user has on screen (`ai_exposure`: `never`); a remote worker must
  keep it per user.

## Not done / open

- Not seen: the Tauri WebView2 window and several real app windows (the leader election, relay, handover and
  reconnect were observed in Chromium tabs on the dev origin, with `livehub.ts` imported by hand — nothing in the app
  imports it yet), and quote deltas from a live source (fixtures have no quote prices).
- Every delta is serialised once per connection; with many connections following the same topics a shared
  serialisation per (topic, prev, seq) would cut the CPU of the 30-connection case.
- `job:` and `news` producers are not written; ALGO jobs and the news poller can publish when they move to push.
