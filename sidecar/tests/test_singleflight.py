"""Single-flight: concurrent requests for one cached file, kv entry or brapi quote share a single fetch; errors reach
every waiter; temp files are unique per writer and meta writes atomic; a corrupt meta.json counts as missing."""

import _isolation  # noqa: F401

import itertools
import json
import sqlite3
import threading
import time
import unittest
from unittest import mock

from personalbb_worker import kvcache, net, store
from personalbb_worker.net import SingleFlight, SourceError
from personalbb_worker.sources import brapi

_ids = itertools.count()
WAIT = 5  # seconds; generous so a slow CI box never flakes


def run_threads(n: int, fn) -> tuple[list, list]:
    """Start n threads running fn(): (threads, results), filled in as they finish (an exception is a result)."""
    out = [None] * n

    def work(i):
        try:
            out[i] = fn()
        except BaseException as e:  # noqa: BLE001 — the tests assert on it
            out[i] = e
        finally:
            store.close()  # the thread's own sqlite connection, if it opened one

    threads = [threading.Thread(target=work, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    return threads, out


class Gate:
    """A fake fetch that blocks until released, counting calls; waiters pile up behind the first."""

    def __init__(self, result=None, error: BaseException | None = None):
        self.calls, self.entered, self.release = 0, threading.Event(), threading.Event()
        self.result, self.error = result, error

    def __call__(self, *a, **k):
        self.calls += 1
        self.entered.set()
        self.release.wait(WAIT)
        if self.error:
            raise self.error
        return self.result


def finish(threads, gate: Gate, waiting_for=lambda: True) -> None:
    assert gate.entered.wait(WAIT)
    deadline = time.time() + WAIT
    while not waiting_for() and time.time() < deadline:
        time.sleep(0.005)
    time.sleep(0.05)  # let the other threads reach the flight
    gate.release.set()
    for t in threads:
        t.join(WAIT)


class SingleFlightTest(unittest.TestCase):
    def test_one_call_for_concurrent_callers(self):
        sf, gate = SingleFlight(), Gate(result=42)
        threads, out = run_threads(6, lambda: sf.do("k", gate))
        finish(threads, gate)
        self.assertEqual(out, [42] * 6)
        self.assertEqual(gate.calls, 1)
        self.assertFalse(sf.active("k"))

    def test_exception_reaches_every_waiter_and_nothing_leaks(self):
        sf, gate = SingleFlight(), Gate(error=SourceError("x", "HTTP 503", 503))
        threads, out = run_threads(4, lambda: sf.do("k", gate))
        finish(threads, gate)
        self.assertTrue(all(isinstance(e, SourceError) for e in out))
        self.assertEqual(gate.calls, 1)
        self.assertEqual(sf._calls, {})
        self.assertEqual(sf.do("k", lambda: "next"), "next")  # the key is free again

    def test_reentrant_call_does_not_deadlock(self):
        sf = SingleFlight()
        self.assertEqual(sf.do("k", lambda: sf.do("k", lambda: "inner")), "inner")

    def test_distinct_keys_run_in_parallel(self):
        sf, gate = SingleFlight(), Gate(result="slow")
        threads, out = run_threads(1, lambda: sf.do("a", gate))
        self.assertTrue(gate.entered.wait(WAIT))
        self.assertEqual(sf.do("b", lambda: "fast"), "fast")
        gate.release.set()
        threads[0].join(WAIT)
        self.assertEqual(out, ["slow"])


class CachedFileTest(unittest.TestCase):
    def setUp(self):
        self.source = f"T sf {next(_ids)}"
        self.folder = net.raw_root() / self.source.lower().replace(" ", "_")

    def test_concurrent_callers_share_one_download(self):
        gate = Gate(result=b"payload")
        path = self.folder / "f.bin"
        with mock.patch.object(net, "get_bytes", gate):
            threads, out = run_threads(5, lambda: net.cached_file("https://x.test/f", self.source, "f.bin", 3600))
            finish(threads, gate, lambda: net.file_in_flight(path))
        self.assertEqual(gate.calls, 1)
        self.assertTrue(all(o[0] == path for o in out))
        self.assertEqual({o[1]["fetched_at"] for o in out}, {out[0][1]["fetched_at"]})
        self.assertEqual(path.read_bytes(), b"payload")
        self.assertEqual(json.loads((self.folder / "f.bin.meta.json").read_text())["ttl"], 3600)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["f.bin", "f.bin.meta.json"])

    def test_waiters_get_private_meta(self):
        with mock.patch.object(net, "get_bytes", return_value=b"x"):
            _, meta = net.cached_file("https://x.test/g", self.source, "g.bin", 3600)
        meta["stale"] = True
        _, again = net.cached_file("https://x.test/g", self.source, "g.bin", 3600)
        self.assertNotIn("stale", again)

    def test_error_reaches_every_waiter(self):
        gate = Gate(error=SourceError(self.source, "HTTP 503", 503))
        with mock.patch.object(net, "get_bytes", gate):
            threads, out = run_threads(3, lambda: net.cached_file("https://x.test/e", self.source, "e.bin", 3600))
            finish(threads, gate, lambda: net.file_in_flight(self.folder / "e.bin"))
        self.assertEqual(gate.calls, 1)
        self.assertTrue(all(isinstance(e, SourceError) for e in out))
        self.assertFalse(net.file_in_flight(self.folder / "e.bin"))

    def test_corrupt_meta_counts_as_missing(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "c.bin").write_bytes(b"old")
        for torn in ('{"url": "https://x.te', "[]", '{"fetched_epoch": "yesterday"}'):
            with self.subTest(meta=torn):
                (self.folder / "c.bin.meta.json").write_text(torn)
                with mock.patch.object(net, "get_bytes", return_value=b"new") as g:
                    path, meta = net.cached_file("https://x.test/c", self.source, "c.bin", 3600)
                g.assert_called_once()
                self.assertEqual(path.read_bytes(), b"new")
                self.assertNotIn("stale", meta)

    def test_stale_copy_served_when_refresh_fails(self):
        with mock.patch.object(net, "get_bytes", return_value=b"v1"):
            net.cached_file("https://x.test/s", self.source, "s.bin", 3600)
        with mock.patch.object(net, "get_bytes", side_effect=SourceError(self.source, "HTTP 503", 503)):
            path, meta = net.cached_file("https://x.test/s", self.source, "s.bin", 0)
        self.assertTrue(meta["stale"])
        self.assertEqual(path.read_bytes(), b"v1")

    def test_temp_names_unique_and_cleaned_on_failure(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        seen = []
        real_replace = net.os.replace

        def spy(src, dst):
            seen.append(src)
            real_replace(src, dst)

        with mock.patch.object(net.os, "replace", spy):
            net._atomic_write(self.folder / "t.bin", b"a")
            net._atomic_write(self.folder / "t.bin", b"b")
        self.assertEqual(len(set(seen)), 2)
        self.assertTrue(all(s.endswith(net.PART_SUFFIX) and "/.t.bin." in s.replace("\\", "/") for s in seen))
        with mock.patch.object(net.os, "replace", side_effect=PermissionError("in use")), self.assertRaises(PermissionError):
            net._atomic_write(self.folder / "t.bin", b"c")
        self.assertEqual([p.name for p in self.folder.iterdir()], ["t.bin"])
        self.assertEqual((self.folder / "t.bin").read_bytes(), b"b")

    def test_hit_marks_use_in_atime_and_keeps_mtime(self):
        with mock.patch.object(net, "get_bytes", return_value=b"x"):
            path, _ = net.cached_file("https://x.test/h", self.source, "h.bin", 3600)
        old = time.time() - 10 * 86400
        net.os.utime(path, (old, old))
        mtime_ns = path.stat().st_mtime_ns
        net.cached_file("https://x.test/h", self.source, "h.bin", 3600)
        st = path.stat()
        self.assertGreater(st.st_atime, time.time() - 60)
        self.assertEqual(st.st_mtime_ns, mtime_ns)


class KvCacheTest(unittest.TestCase):
    def setUp(self):
        self.key = f"test:sf:{next(_ids)}"

    def test_concurrent_misses_share_one_fetch_and_get_private_copies(self):
        gate = Gate(result={"rows": [1, 2]})
        threads, out = run_threads(5, lambda: kvcache.cached(self.key, 3600, gate))
        finish(threads, gate, lambda: kvcache._flights.active(self.key))
        self.assertEqual(gate.calls, 1)
        self.assertTrue(all(o[0] == {"rows": [1, 2]} and o[2] is False for o in out))
        out[0][0]["rows"].append(3)
        self.assertEqual(out[1][0], {"rows": [1, 2]})
        self.assertEqual(kvcache.cached(self.key, 3600, gate)[0], {"rows": [1, 2]})
        self.assertEqual(gate.calls, 1)

    def test_stale_copy_shared_when_refresh_fails(self):
        kvcache.cached(self.key, 3600, lambda: {"v": 1})
        gate = Gate(error=SourceError("x", "network error"))
        threads, out = run_threads(3, lambda: kvcache.cached(self.key, 0, gate))
        finish(threads, gate, lambda: kvcache._flights.active(self.key))
        self.assertEqual(gate.calls, 1)
        self.assertTrue(all(o[0] == {"v": 1} and o[2] is True for o in out))

    def test_error_without_copy_reaches_every_waiter(self):
        gate = Gate(error=SourceError("x", "HTTP 500", 500))
        threads, out = run_threads(3, lambda: kvcache.cached(self.key, 3600, gate))
        finish(threads, gate, lambda: kvcache._flights.active(self.key))
        self.assertTrue(all(isinstance(e, SourceError) for e in out))
        self.assertFalse(kvcache._flights.active(self.key))

    def test_use_recorded_for_cachegc(self):
        kvcache.cached(self.key, 3600, lambda: [1])
        self.assertIn(self.key, kvcache.pending_touches())
        self.assertTrue(net.flush_side_writes())
        row = store.one("SELECT at FROM kv_access WHERE k=?", (self.key,))
        self.assertAlmostEqual(row["at"], time.time(), delta=60)

    def test_hit_never_waits_for_a_busy_database(self):
        kvcache.cached(self.key, 3600, lambda: [1])
        self.assertTrue(net.flush_side_writes())
        kvcache.forget([self.key])  # as after a restart: the next hit records a use
        blocker = sqlite3.connect(store._DB_PATH, timeout=0)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        self.assertEqual(kvcache.cached(self.key, 3600, lambda: [2])[0], [1])
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertFalse(net.flush_side_writes())  # stays pending while the database is busy
        self.assertIn(self.key, kvcache.pending_touches())
        blocker.rollback()
        self.assertTrue(net.flush_side_writes())
        self.assertNotIn(self.key, kvcache.pending_touches())

    def test_corrupt_row_refetched(self):
        store.kv_set(self.key, "{not json")
        self.assertEqual(kvcache.cached(self.key, 3600, lambda: "fresh")[:1], ("fresh",))


class BrapiQuoteTest(unittest.TestCase):
    PAYLOAD = {"results": [{"symbol": "X", "regularMarketPrice": 10.0, "historicalDataPrice": [
        {"date": 1767225600, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 100}],
        "dividendsData": {}}]}  # proceeds reported (none): brapi._ingest writes "dividends" only then

    def test_one_request_per_ticker_and_range(self):
        ticker = f"SFQ{next(_ids)}"
        gate = Gate(result=self.PAYLOAD)
        key = brapi.cache_key(ticker, "1mo")
        # one v1 request per key: pinned to the no-token path (v1 only), whatever test key the machine holds; the v2
        # round (three requests per key, still one flight) is covered in test_brapi_v2_stocks
        with mock.patch.object(brapi.config, "BRAPI_TOKEN", None), mock.patch.object(brapi, "get_json", gate):
            threads, out = run_threads(4, lambda: brapi.quote(ticker, "1mo"))
            finish(threads, gate, lambda: brapi._flights.active(key))
            self.assertEqual(gate.calls, 1)
            self.assertTrue(all(o["price"] == 10.0 and o["ticker"] == ticker for o in out))
            out[0]["dividends"].append("mutated")
            self.assertEqual(out[1]["dividends"], [])
            brapi.quote(ticker, "5d")  # another range is another request
        self.assertEqual(gate.calls, 2)
        self.assertTrue(net.flush_side_writes())
        self.assertIsNotNone(store.one("SELECT at FROM kv_access WHERE k=?", (key,)))

    def test_superseded_keys(self):
        self.assertTrue(brapi.is_superseded_key("brapi:PETR4:3mo"))
        self.assertTrue(brapi.is_superseded_key("brapi:PETR4:max:v2"))
        self.assertFalse(brapi.is_superseded_key(brapi.cache_key("PETR4", "max")))
        self.assertFalse(brapi.is_superseded_key("brapi:lista"))
        self.assertFalse(brapi.is_superseded_key("macro:brapi:^BVSP:5d:1"))


if __name__ == "__main__":
    unittest.main()
