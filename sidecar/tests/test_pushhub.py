"""PL-3 push hub, pure logic with a fake clock: snapshot then delta, conflation, sequence and gap → resync, deletions,
caps, expiry, release on close; the on-demand producer loop (quotes) with a fake fetch."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins state/data dirs and PROFILE=test)

import threading
import time
import unittest

from personalbb_worker import pushhub, pushproducers
from personalbb_worker.pushhub import Hub, Refused


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def tick(self, s):
        self.t += s


class Client:
    """The reference client rules (livehub-core.ts implements the same): apply a snapshot, apply a delta only onto
    the seq it names, otherwise report the gap and ignore deltas until a snapshot."""

    def __init__(self):
        self.state, self.seq, self.gaps = {}, {}, []

    def apply(self, m):
        topic = m["topic"]
        if m["t"] == "snap":
            self.state[topic], self.seq[topic] = dict(m["data"]), m["seq"]
        elif m["t"] == "delta":
            if self.seq.get(topic) != m["prev"]:
                self.gaps.append(topic)
                self.seq.pop(topic, None)
                return False
            st = self.state[topic]
            st.update(m["data"])
            for k in m.get("del", []):
                st.pop(k, None)
            self.seq[topic] = m["seq"]
        return True


class HubCase(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.hub = Hub(clock=self.clock, max_topics=8, topic_ttl=60)
        self.changes = []
        self.hub.register("t", lambda fam: self.changes.append(fam))
        self.wakes = []
        self.hub.notify = lambda: self.wakes.append(self.clock())
        self.sub = self.hub.open("c1", flush_ms=250)

    def flush(self, cid="c1"):
        self.clock.tick(0.25)
        return self.hub.collect(cid)


class SnapshotDeltaTest(HubCase):
    def test_snapshot_first_then_only_changed_fields(self):
        self.hub.publish("t:a", {"x": 1, "y": 2})
        self.assertEqual(self.hub.subscribe("c1", ["t:a"]), (["t:a"], []))
        self.assertEqual(self.flush(), [{"t": "snap", "topic": "t:a", "seq": 1, "data": {"x": 1, "y": 2}}])
        self.hub.publish("t:a", {"x": 1, "y": 3})
        self.assertEqual(self.flush(), [{"t": "delta", "topic": "t:a", "seq": 2, "prev": 1, "data": {"y": 3}}])
        self.hub.publish("t:a", {"x": 1, "y": 3})                    # nothing changed: no seq, nothing to send
        self.assertEqual(self.hub.state("t:a")[0], 2)
        self.assertEqual(self.flush(), [])

    def test_subscribe_before_any_state_gets_a_snapshot_on_first_publish(self):
        self.hub.subscribe("c1", ["t:new"])
        self.assertEqual(self.flush(), [])
        self.hub.publish("t:new", {"v": 1})
        self.assertEqual(self.flush()[0]["t"], "snap")

    def test_flush_interval_holds_messages_back(self):
        self.hub.subscribe("c1", ["t:a"])
        self.hub.publish("t:a", {"v": 1})
        self.assertEqual(len(self.flush()), 1)
        self.hub.publish("t:a", {"v": 2})
        self.clock.tick(0.1)
        self.assertEqual(self.hub.collect("c1"), [])                  # 100 ms after the last flush: not yet
        self.assertAlmostEqual(self.hub.due("c1"), self.clock() + 0.15)
        self.clock.tick(0.15)
        self.assertEqual(self.hub.collect("c1")[0]["data"], {"v": 2})

    def test_an_idle_subscriber_lingers_briefly_so_a_burst_goes_out_together(self):
        self.hub.subscribe("c1", ["t:a", "t:b"])
        self.clock.tick(5)                                            # idle for long
        self.hub.publish("t:a", {"v": 1})
        self.assertAlmostEqual(self.hub.due("c1"), self.clock() + pushhub.LINGER_S)
        self.clock.tick(0.004)
        self.hub.publish("t:b", {"v": 1})                             # the rest of the producer's loop
        self.assertEqual(self.hub.collect("c1"), [])
        self.clock.tick(0.006)
        self.assertEqual([m["topic"] for m in self.hub.collect("c1")], ["t:a", "t:b"])

    def test_a_large_snapshot_goes_out_in_pieces(self):
        names = [f"t:{i:02d}" for i in range(5)]
        for n in names:
            self.hub.publish(n, {"v": n})
        self.hub.subs["c1"].max_topics = 10
        self.hub.subscribe("c1", names)
        self.clock.tick(1)
        first = self.hub.collect("c1", limit=2)
        self.assertEqual([m["topic"] for m in first], names[:2])
        self.assertLessEqual(self.hub.due("c1"), self.clock())      # the rest is due at once, not after the interval
        self.assertEqual([m["topic"] for m in self.hub.collect("c1", limit=2)], names[2:4])
        self.assertEqual([m["topic"] for m in self.hub.collect("c1", limit=2)], names[4:])
        self.assertIsNone(self.hub.due("c1"))

    def test_conflation_keeps_the_last_value_of_each_field(self):
        self.hub.subscribe("c1", ["t:a"])
        self.hub.publish("t:a", {"x": 0, "y": 0})
        self.flush()
        for i in range(1, 6):
            self.hub.publish("t:a", {"x": i, "y": 0})
        self.hub.publish("t:a", {"y": 9})
        (m,) = self.flush()
        self.assertEqual((m["seq"], m["prev"], m["data"]), (7, 1, {"x": 5, "y": 9}))
        self.assertEqual(self.hub.subs["c1"].conflated, 4)
        self.assertEqual(self.hub.snapshot()["conflated"], 4)

    def test_replace_deletes_missing_fields_and_a_later_set_undeletes(self):
        self.hub.subscribe("c1", ["t:a"])
        self.hub.publish("t:a", {"x": 1, "err": "boom"})
        self.flush()
        self.hub.publish("t:a", {"x": 2}, replace=True)
        (m,) = self.flush()
        self.assertEqual((m["data"], m["del"]), ({"x": 2}, ["err"]))
        self.hub.publish("t:a", {"x": 3}, replace=True)
        self.hub.publish("t:a", {"x": 3, "err": "again"})
        (m,) = self.flush()
        self.assertNotIn("del", m)
        self.assertEqual(m["data"], {"x": 3, "err": "again"})

    def test_nan_and_infinity_become_null(self):
        self.hub.subscribe("c1", ["t:a"])
        self.hub.publish("t:a", {"x": float("nan"), "y": [float("inf"), 1.0]})
        self.assertEqual(self.flush()[0]["data"], {"x": None, "y": [None, 1.0]})
        self.hub.publish("t:a", {"x": float("nan")})               # NaN again is not a change
        self.assertEqual(self.flush(), [])

    def test_wake_only_when_a_subscriber_goes_from_idle_to_due(self):
        self.hub.subscribe("c1", ["t:a", "t:b"])
        self.wakes.clear()
        for i in range(5):
            self.hub.publish("t:a", {"v": i})
            self.hub.publish("t:b", {"v": i})
        self.assertEqual(len(self.wakes), 1)
        self.flush()
        self.hub.publish("t:a", {"v": 99})
        self.assertEqual(len(self.wakes), 2)


class GapTest(HubCase):
    def test_a_lost_delta_is_detected_and_resync_sends_a_snapshot(self):
        client = Client()
        self.hub.subscribe("c1", ["t:a"])
        self.hub.publish("t:a", {"x": 1, "y": 1})
        for m in self.flush():
            client.apply(m)
        self.hub.publish("t:a", {"x": 2})
        lost = self.flush()                                          # never reaches the client
        self.assertEqual(len(lost), 1)
        self.hub.publish("t:a", {"y": 5})
        (m,) = self.flush()
        self.assertFalse(client.apply(m))                            # prev 2 but the client is at 1: a gap
        self.assertEqual(client.gaps, ["t:a"])
        self.assertEqual(client.state["t:a"], {"x": 1, "y": 1})      # nothing applied past the gap
        self.assertEqual(self.hub.resync("c1", client.gaps), ["t:a"])
        self.hub.publish("t:a", {"y": 6})                            # published meanwhile: folded into the snapshot
        (m,) = self.flush()
        self.assertEqual(m["t"], "snap")
        self.assertTrue(client.apply(m))
        self.assertEqual(client.state["t:a"], {"x": 2, "y": 6})
        self.hub.publish("t:a", {"x": 3})
        (m,) = self.flush()
        self.assertTrue(client.apply(m))
        self.assertEqual(client.state["t:a"], {"x": 3, "y": 6})

    def test_two_subscribers_have_independent_sequences(self):
        self.hub.open("c2", flush_ms=1000)
        self.hub.subscribe("c1", ["t:a"])
        self.hub.subscribe("c2", ["t:a"])
        self.hub.publish("t:a", {"v": 1})
        self.assertEqual(self.flush("c1")[0]["seq"], 1)
        self.hub.publish("t:a", {"v": 2})
        self.assertEqual(self.flush("c1")[0]["prev"], 1)
        self.clock.tick(1)
        (m,) = self.hub.collect("c2")
        self.assertEqual((m["t"], m["seq"], m["data"]), ("snap", 2, {"v": 2}))


class LimitsTest(HubCase):
    def test_refusals(self):
        self.hub.register("q")
        self.hub.subs["c1"].max_topics = 2
        added, refused = self.hub.subscribe("c1", ["t:a", "BAD topic", "nofamily:x", "t:b", "t:c", "q"])
        self.assertEqual(added, ["t:a", "t:b"])
        self.assertEqual({r["topic"]: r["reason"] for r in refused},
                         {"BAD topic": "invalid", "nofamily:x": "unknown", "t:c": "limit", "q": "limit"})
        with self.assertRaises(Refused):
            self.hub.publish("nofamily:x", {"v": 1})
        with self.assertRaises(Refused):
            self.hub.publish("t:big", {"v": "x" * (pushhub.MAX_PAYLOAD + 1)})
        with self.assertRaises(KeyError):
            self.hub.subscribe("nobody", ["t:a"])

    def test_flush_interval_is_clamped(self):
        self.assertEqual(self.hub.open("fast", flush_ms=1).flush_s, 0.05)
        self.assertEqual(self.hub.open("slow", flush_ms=10 ** 6).flush_s, 5.0)

    def test_full_hub_refuses_new_topics_until_idle_ones_expire(self):
        for i in range(8):
            self.assertEqual(self.hub.publish(f"t:{i}", {"v": i}), 1)
        self.assertIsNone(self.hub.publish("t:extra", {"v": 1}))
        self.assertEqual(self.hub.subscribe("c1", ["t:extra"])[1], [{"topic": "t:extra", "reason": "full"}])
        self.hub.subscribe("c1", ["t:0"])
        self.clock.tick(61)
        self.assertEqual(self.hub.publish("t:extra", {"v": 1}), 1)   # made room: 7 unfollowed topics expired
        self.assertEqual(set(self.hub.topics), {"t:0", "t:extra"})  # the followed one stays


class ExpiryAndReleaseTest(HubCase):
    def test_idle_unfollowed_topics_expire_followed_ones_stay(self):
        self.hub.publish("t:a", {"v": 1})
        self.hub.publish("t:b", {"v": 1})
        self.hub.subscribe("c1", ["t:b"])
        self.clock.tick(59)
        self.assertEqual(self.hub.expire(), 0)
        self.clock.tick(2)
        self.assertEqual(self.hub.expire(), 1)
        self.assertEqual(set(self.hub.topics), {"t:b"})

    def test_close_releases_every_follow_and_tells_the_family(self):
        self.hub.subscribe("c1", ["t:a", "t:b"])
        self.assertEqual(self.hub.wanted("t"), ["t:a", "t:b"])
        self.changes.clear()
        self.hub.close("c1")
        self.assertEqual(self.hub.wanted("t"), [])
        self.assertEqual(self.changes, ["t"])
        self.assertEqual(self.hub.subs, {})
        self.assertTrue(all(not t.subs for t in self.hub.topics.values()))
        self.clock.tick(61)
        self.hub.expire()
        self.assertEqual(self.hub.topics, {})                      # kept warm for the TTL, then gone

    def test_unsubscribe_stops_deltas_and_drop_sends_gone(self):
        self.hub.subscribe("c1", ["t:a", "t:b"])
        self.hub.publish("t:a", {"v": 1})
        self.hub.publish("t:b", {"v": 1})
        self.flush()
        self.assertEqual(self.hub.unsubscribe("c1", ["t:a", "t:zz"]), ["t:a"])
        self.hub.publish("t:a", {"v": 2})
        self.assertEqual(self.flush(), [])
        self.hub.drop("t:b", "ended")
        self.assertEqual(self.hub.collect("c1"), [{"t": "gone", "topic": "t:b", "reason": "ended"}])


class ThreadSafetyTest(unittest.TestCase):
    def test_publishers_on_many_threads_and_a_collector_agree(self):
        hub = Hub()
        hub.register("p")
        hub.open("c", flush_ms=50)
        hub.subscribe("c", [f"p:{i}" for i in range(20)])
        client, stop = Client(), threading.Event()

        def pub(i):
            for n in range(300):
                hub.publish(f"p:{i}", {"n": n, "i": i})
        threads = [threading.Thread(target=pub, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()

        def collect():
            while not stop.is_set():
                for m in hub.collect("c", force=True):
                    self.assertTrue(client.apply(m), m)
                time.sleep(0.001)
        c = threading.Thread(target=collect)
        c.start()
        for t in threads:
            t.join()
        stop.set()
        c.join()
        for m in hub.collect("c", force=True):
            client.apply(m)
        self.assertEqual(client.gaps, [])
        self.assertEqual({k: v["n"] for k, v in client.state.items()}, {f"p:{i}": 299 for i in range(20)})


class OnDemandProducerTest(unittest.TestCase):
    def wait(self, cond, timeout=5):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        return cond()

    def test_quote_loop_runs_only_while_followed_and_uses_the_row_path(self):
        hub = Hub()
        calls = []

        def fetch(sid):
            calls.append(sid)
            return {"id": sid, "last": 10.0 + len(calls), "pct": 0.01}
        prods = pushproducers.install(hub, quote_fetch=fetch)
        q = prods["quote"]
        q.cadence = 0.2
        self.addCleanup(lambda: [p.stop() for p in prods.values()])
        self.assertFalse(q.running)
        self.assertEqual(calls, [])                                  # nobody follows: nothing fetched
        hub.open("c", flush_ms=50)
        hub.subscribe("c", ["quote:PETR4", "quote:vale3", "quote:BOVA11"])
        self.assertTrue(self.wait(lambda: q.running))
        self.assertTrue(self.wait(lambda: hub.state("quote:PETR4") and hub.state("quote:BOVA11") and hub.state("quote:vale3")))
        self.assertEqual(hub.state("quote:vale3")[1]["error"], "id inválido / invalid id")  # ids are upper-case
        self.assertTrue(self.wait(lambda: q.rounds >= 3))
        self.assertTrue(set(calls) == {"PETR4", "BOVA11"})
        hub.subscribe("c", ["quote:ITUB4"])
        self.assertTrue(self.wait(lambda: hub.state("quote:ITUB4") is not None, 1.0))
        hub.close("c")
        self.assertTrue(self.wait(lambda: not q.running))           # the last follower left: the thread is gone
        n = len(calls)
        time.sleep(0.5)
        self.assertEqual(len(calls), n)
        self.assertFalse(any(t.name.startswith("push-quote") for t in threading.enumerate()))

    def test_clock_topic(self):
        hub = Hub()
        prods = pushproducers.install(hub, quote_fetch=lambda s: {})
        self.addCleanup(lambda: [p.stop() for p in prods.values()])
        hub.open("c", flush_ms=50)
        hub.subscribe("c", ["sys:clock"])
        self.assertTrue(self.wait(lambda: hub.state("sys:clock") is not None))
        seq, data = hub.state("sys:clock")
        self.assertLess(abs(data["ts"] - time.time() * 1000), 5000)
        hub.close("c")
        self.assertTrue(self.wait(lambda: not prods["sys"].running))


if __name__ == "__main__":
    unittest.main()
