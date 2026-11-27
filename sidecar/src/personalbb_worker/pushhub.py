"""Push hub (PL-3): topics, last full state, snapshot-then-delta, per-subscriber conflation, sequence numbers, expiry.

Pure logic: no sockets, no threads of its own, an injectable clock. pushserver.py owns the sockets (one broadcaster
thread) and the HTTP routes; producers (pushquotes.py, …) call HUB.publish from any thread. docs/push.md has the
protocol and the rules.

Model
  topic       "family:key" (quote:PETR4, job:abc, news) — a dict of fields, the topic's last full state, and `seq`,
              which grows by one on every publish that changes something.
  subscriber  one push connection: the topics it follows, and per topic the seq it was last sent plus the fields
              changed since (`pending`). A publish only merges into `pending`: a field that changes five times between
              two flushes is sent once, with its last value (conflation). Memory per subscriber is therefore bounded by
              its topics x their fields, whatever the publish rate.
  flush       collect(conn) returns what is due — at most once per the connection's flush interval: a SNAPSHOT
              (whole state) for a topic the subscriber has not seen yet or asked to resync, else a DELTA (changed
              fields, deleted fields) carrying `seq` and `prev`, the seq it applies onto. A client whose own seq is not
              `prev` has missed something and must ask for a snapshot (resync); it never applies a delta past a gap.
  expiry      a topic nobody follows and nobody published for `topic_ttl` seconds is dropped; at `max_topics` a new
              topic is refused (producers get None back) unless an expired one can make room.
"""

import json
import math
import re
import threading
import time

TOPIC_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}(?::[A-Za-z0-9._\-=^:]{1,64})?$")

MAX_TOPICS = 4096          # topics held by the hub at once (state of each kept while followed or fresh)
TOPIC_TTL = 120.0          # seconds an unfollowed, unpublished topic is kept (a panel that comes back finds it warm)
MAX_PAYLOAD = 16 * 1024    # bytes of one topic's state as JSON: a topic is a quote, a book level set, a job — not a table
TOPICS_PER_CONN = 512      # topics one connection may follow
FLUSH_MS = 250             # default flush interval per connection (docs/push.md: why 250 ms)
FLUSH_MIN_MS, FLUSH_MAX_MS = 50, 5000
LINGER_S = 0.01           # an idle subscriber's first change waits this long for the rest of the producer's burst


class Refused(ValueError):
    """A publish the hub will not take (unknown family, bad topic, payload too large)."""


def family_of(topic: str) -> str:
    return topic.split(":", 1)[0]


def _clean(v):
    """JSON-safe value: NaN / ±Inf become None (they would also never compare equal, so every publish would differ)."""
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return v


class _Topic:
    __slots__ = ("name", "state", "seq", "updated", "subs", "publishes")

    def __init__(self, name: str, now: float):
        self.name, self.state, self.seq, self.updated = name, {}, 0, now
        self.subs: set[str] = set()
        self.publishes = 0


class _Follow:
    """One subscriber's view of one topic."""
    __slots__ = ("seq", "pending", "deleted", "snap")

    def __init__(self):
        self.seq = 0                  # the seq this subscriber was last sent (0: nothing yet)
        self.pending: dict = {}       # fields changed since, last value wins (conflation)
        self.deleted: set = set()     # fields removed since
        self.snap = True              # the next message for this topic is a snapshot


class Subscriber:
    __slots__ = ("id", "flush_s", "max_topics", "follows", "dirty", "control", "last_flush", "opened", "sent_msgs",
                 "conflated", "dirty_since", "linger")

    def __init__(self, cid: str, flush_s: float, max_topics: int, now: float):
        self.id, self.flush_s, self.max_topics = cid, flush_s, max_topics
        self.follows: dict[str, _Follow] = {}
        self.dirty: set[str] = set()          # topics with something to send
        self.control: list[dict] = []         # messages that go out at the next turn, interval or not (gone, …)
        self.last_flush = -1e18
        self.dirty_since = now
        self.linger = LINGER_S
        self.opened = now
        self.sent_msgs = 0
        self.conflated = 0                    # field updates that overwrote a pending value (never sent)

    def due(self) -> float | None:
        """When this subscriber has something to send (monotonic time), or None."""
        if self.control:
            return -1e18
        return self.data_due()

    def data_due(self) -> float | None:
        """When the snapshots / deltas are due (control messages aside)."""
        if not self.dirty:
            return None
        # Leading edge after an idle spell (linger: the rest of a burst — a producer publishing 200 topics in a loop —
        # goes in the same flush), then at most once per flush interval.
        return max(self.last_flush + self.flush_s, self.dirty_since + self.linger)

    def mark(self, topic: str, now: float) -> bool:
        """Topic has something to send; True when the subscriber had nothing due before (the broadcaster must wake)."""
        idle = not self.dirty and not self.control
        if not self.dirty:
            self.dirty_since = now
        self.dirty.add(topic)
        return idle


class Family:
    __slots__ = ("name", "on_change", "doc")

    def __init__(self, name: str, on_change=None, doc: str = ""):
        self.name, self.on_change, self.doc = name, on_change, doc


class Hub:
    """Thread-safe. `notify` is called (outside the lock) when a subscriber that had nothing due gets something: the
    broadcaster sets it to wake its selector."""

    def __init__(self, clock=time.monotonic, max_topics: int = MAX_TOPICS, topic_ttl: float = TOPIC_TTL,
                 max_payload: int = MAX_PAYLOAD):
        self.clock = clock
        self.max_topics, self.topic_ttl, self.max_payload = max_topics, topic_ttl, max_payload
        self._lock = threading.RLock()
        self.topics: dict[str, _Topic] = {}
        self.subs: dict[str, Subscriber] = {}
        self.families: dict[str, Family] = {}
        self.notify = None
        self.published = self.refused = self.expired = self.dropped_full = 0

    # ---------------------------------------------------------------- families (producers)

    def register(self, family: str, on_change=None, doc: str = "") -> None:
        """Declare a topic family. on_change(family) runs (outside the lock, in the thread that changed it) whenever
        the set of followed topics of the family changes; the producer then reads wanted(family)."""
        if not re.match(r"^[a-z][a-z0-9_]{0,23}$", family):
            raise ValueError(f"bad family {family!r}")
        with self._lock:
            self.families[family] = Family(family, on_change, doc)

    def wanted(self, family: str) -> list[str]:
        """Topics of the family that at least one subscriber follows (sorted)."""
        with self._lock:
            return sorted(t.name for t in self.topics.values() if t.subs and family_of(t.name) == family)

    def _changed_families(self, names) -> None:
        for fam in sorted({family_of(n) for n in names}):
            f = self.families.get(fam)
            if f is not None and f.on_change is not None:
                try:
                    f.on_change(fam)
                except Exception:  # noqa: BLE001 — a producer's bug must not break subscriptions
                    import traceback
                    traceback.print_exc()

    # ---------------------------------------------------------------- publish

    def publish(self, topic: str, data: dict, replace: bool = False) -> int | None:
        """Merge `data` into the topic's state (replace=True: `data` becomes the whole state, missing fields are
        deleted). Returns the topic's seq, or None when the hub is full. Raises Refused for an unknown family, a bad
        topic name or a payload over max_payload."""
        if not TOPIC_RE.match(topic or ""):
            raise Refused(f"bad topic {topic!r}")
        if family_of(topic) not in self.families:
            raise Refused(f"unknown topic family {family_of(topic)!r}")
        if not isinstance(data, dict):
            raise Refused("payload must be an object")
        data = _clean(data)
        wake = False
        with self._lock:
            now = self.clock()
            t = self.topics.get(topic)
            if t is None:
                if len(self.topics) >= self.max_topics:
                    self._expire(now)
                if len(self.topics) >= self.max_topics:
                    self.dropped_full += 1
                    return None
                t = self.topics[topic] = _Topic(topic, now)
            changed = {k: v for k, v in data.items() if k not in t.state or t.state[k] != v}
            deleted = [k for k in t.state if k not in data] if replace else []
            t.updated = now
            if not changed and not deleted:
                return t.seq
            new_state = {k: v for k, v in t.state.items() if k not in deleted}
            new_state.update(changed)
            if len(json.dumps(new_state, ensure_ascii=False, default=str)) > self.max_payload:
                self.refused += 1
                raise Refused(f"payload of {topic} over {self.max_payload} bytes")
            t.state = new_state
            t.seq += 1
            t.publishes += 1
            self.published += 1
            for cid in t.subs:
                s = self.subs[cid]
                f = s.follows[topic]
                if not f.snap:
                    for k in deleted:
                        f.pending.pop(k, None)
                        f.deleted.add(k)
                    for k, v in changed.items():
                        if k in f.pending:
                            s.conflated += 1
                        f.pending[k] = v
                        f.deleted.discard(k)
                wake = s.mark(topic, now) or wake
            seq = t.seq
        if wake and self.notify is not None:
            self.notify()
        return seq

    def drop(self, topic: str, reason: str = "gone") -> None:
        """The topic no longer exists (a job ended and was pruned): its followers get {"t": "gone"}."""
        with self._lock:
            t = self.topics.pop(topic, None)
            if t is None:
                return
            for cid in t.subs:
                s = self.subs[cid]
                s.follows.pop(topic, None)
                s.dirty.discard(topic)
                s.control.append({"t": "gone", "topic": topic, "reason": reason})
        if self.notify is not None:
            self.notify()
        self._changed_families([topic])

    # ---------------------------------------------------------------- subscribers

    def open(self, cid: str, flush_ms: int | None = None, max_topics: int = TOPICS_PER_CONN) -> Subscriber:
        ms = FLUSH_MS if flush_ms is None else max(FLUSH_MIN_MS, min(int(flush_ms), FLUSH_MAX_MS))
        with self._lock:
            if cid in self.subs:
                raise ValueError("connection id in use")
            s = self.subs[cid] = Subscriber(cid, ms / 1000, max_topics, self.clock())
            return s

    def close(self, cid: str) -> None:
        """The connection is gone: everything it held is released."""
        with self._lock:
            s = self.subs.pop(cid, None)
            if s is None:
                return
            names = list(s.follows)
            for name in names:
                t = self.topics.get(name)
                if t is not None:
                    t.subs.discard(cid)
                    t.updated = max(t.updated, self.clock())  # unfollowed now: kept warm for topic_ttl from here
        self._changed_families(names)

    def subscribe(self, cid: str, topics) -> tuple[list[str], list[dict]]:
        """(added, refused [{topic, reason}]). Following a topic again re-sends nothing; a new one gets a snapshot as
        soon as it has state."""
        added, refused = [], []
        wake = False
        with self._lock:
            s = self.subs.get(cid)
            if s is None:
                raise KeyError("unknown connection")
            now = self.clock()
            for name in topics:
                name = str(name)
                if name in s.follows:
                    continue
                if not TOPIC_RE.match(name):
                    refused.append({"topic": name[:80], "reason": "invalid"})
                    continue
                if family_of(name) not in self.families:
                    refused.append({"topic": name, "reason": "unknown"})
                    continue
                if len(s.follows) >= s.max_topics:
                    refused.append({"topic": name, "reason": "limit"})
                    continue
                t = self.topics.get(name)
                if t is None:
                    if len(self.topics) >= self.max_topics:
                        self._expire(now)
                    if len(self.topics) >= self.max_topics:
                        refused.append({"topic": name, "reason": "full"})
                        continue
                    t = self.topics[name] = _Topic(name, now)
                t.subs.add(cid)
                s.follows[name] = _Follow()
                if t.seq:
                    wake = s.mark(name, now) or wake
                added.append(name)
        if wake and self.notify is not None:
            self.notify()
        if added:
            self._changed_families(added)
        return added, refused

    def unsubscribe(self, cid: str, topics) -> list[str]:
        removed = []
        with self._lock:
            s = self.subs.get(cid)
            if s is None:
                raise KeyError("unknown connection")
            now = self.clock()
            for name in topics:
                if s.follows.pop(str(name), None) is None:
                    continue
                s.dirty.discard(name)
                t = self.topics.get(name)
                if t is not None:
                    t.subs.discard(cid)
                    t.updated = max(t.updated, now)
                removed.append(name)
        if removed:
            self._changed_families(removed)
        return removed

    def resync(self, cid: str, topics) -> list[str]:
        """The client saw a gap: the next message of each topic is a snapshot."""
        out = []
        wake = False
        with self._lock:
            s = self.subs.get(cid)
            if s is None:
                raise KeyError("unknown connection")
            now = self.clock()
            for name in topics:
                f = s.follows.get(str(name))
                if f is None:
                    continue
                f.snap, f.pending, f.deleted = True, {}, set()
                t = self.topics.get(name)
                if t is not None and t.seq:
                    wake = s.mark(name, now) or wake
                out.append(name)
        if wake and self.notify is not None:
            self.notify()
        return out

    def collect(self, cid: str, force: bool = False, limit: int | None = None) -> list[dict]:
        """The messages due for this subscriber now (control messages always; snapshots and deltas at most once per
        flush interval unless force). Marks them sent. `limit`: at most that many topics this time — the rest stay
        due at once (the broadcaster serialises a large snapshot in pieces, as the client drains its queue)."""
        with self._lock:
            s = self.subs.get(cid)
            if s is None:
                return []
            now = self.clock()
            out, s.control = s.control, []
            due = s.data_due()
            if due is not None and (force or now >= due):
                names = sorted(s.dirty)
                rest = names[limit:] if limit else []
                for name in (names[:limit] if limit else names):
                    f, t = s.follows.get(name), self.topics.get(name)
                    if f is None or t is None or not t.seq:
                        continue
                    if f.snap:
                        out.append({"t": "snap", "topic": name, "seq": t.seq, "data": dict(t.state)})
                        f.snap = False
                    elif f.pending or f.deleted:
                        msg = {"t": "delta", "topic": name, "seq": t.seq, "prev": f.seq, "data": f.pending}
                        if f.deleted:
                            msg["del"] = sorted(f.deleted)
                        out.append(msg)
                    else:
                        continue
                    f.seq, f.pending, f.deleted = t.seq, {}, set()
                s.dirty = set(rest)
                if not rest:  # a partial flush leaves the remainder due now; the interval restarts after the last piece
                    s.last_flush = now
            s.sent_msgs += len(out)
            return out

    def due(self, cid: str) -> float | None:
        with self._lock:
            s = self.subs.get(cid)
            return None if s is None else s.due()

    # ---------------------------------------------------------------- expiry / inspection

    def _expire(self, now: float) -> int:
        dead = [n for n, t in self.topics.items() if not t.subs and now - t.updated >= self.topic_ttl]
        for n in dead:
            del self.topics[n]
        self.expired += len(dead)
        return len(dead)

    def expire(self) -> int:
        """Drop the topics nobody follows that were not published for topic_ttl (the broadcaster calls it)."""
        with self._lock:
            return self._expire(self.clock())

    def state(self, topic: str) -> tuple[int, dict] | None:
        with self._lock:
            t = self.topics.get(topic)
            return None if t is None or not t.seq else (t.seq, dict(t.state))  # followed but never published: None

    def snapshot(self) -> dict:
        with self._lock:
            fams: dict[str, dict] = {f: {"topics": 0, "followed": 0} for f in self.families}
            for t in self.topics.values():
                d = fams.setdefault(family_of(t.name), {"topics": 0, "followed": 0})
                d["topics"] += 1
                d["followed"] += bool(t.subs)
            return {"topics": len(self.topics), "max_topics": self.max_topics, "topic_ttl_s": self.topic_ttl,
                    "max_payload_bytes": self.max_payload, "subscribers": len(self.subs), "families": fams,
                    "published": self.published, "refused": self.refused, "expired": self.expired,
                    "dropped_full": self.dropped_full,
                    "conflated": sum(s.conflated for s in self.subs.values())}


HUB = Hub()


def publish(topic: str, data: dict, replace: bool = False) -> int | None:
    """Producers: HUB.publish (see Hub.publish)."""
    return HUB.publish(topic, data, replace)
