"""net: the per-source rate limiter on the patchable clock, the invalid-URL error that never chains the URL, and the
raw-file cache provenance that never stores a keyed URL (no network: urlopen / get_bytes are replaced)."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede personalbb_worker imports)

import http.client
import itertools
import json
import threading
import traceback
import unittest
import urllib.error
from unittest import mock

from personalbb_worker import net

_ids = itertools.count()
GAP = 0.11
SECRET = "S3cr3tT0kenValue"


class Clock:
    """A fake monotonic clock; sleeping advances it when `advance` (sequential caller), else only records."""

    def __init__(self, now: float = 1000.0, advance: bool = True):
        self.now, self.advance, self.sleeps = now, advance, []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        if self.advance:
            self.now += s


class LimiterCase(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.sources = [f"T-rl-{next(_ids)}" for _ in range(2)]
        for p in (mock.patch.object(net, "_monotonic", self.clock.monotonic),
                  mock.patch.object(net, "_sleep", self.clock.sleep),
                  mock.patch.dict(net.MIN_INTERVAL, {s: GAP for s in self.sources}),
                  mock.patch.object(net.random, "uniform", side_effect=lambda a, b: b)):
            p.start()
            self.addCleanup(p.stop)


class ThrottleTest(LimiterCase):
    def test_sec_edgar_is_under_fair_access(self):
        self.assertEqual(net.MIN_INTERVAL["SEC EDGAR"], 0.11)
        self.assertLess(1 / net.MIN_INTERVAL["SEC EDGAR"], 10)

    def test_sequential_calls_are_spaced_by_the_gap(self):
        src, n = self.sources[0], 6
        for _ in range(n):
            net._throttle(src)
        self.assertEqual(len(self.clock.sleeps), n - 1)
        self.assertAlmostEqual(sum(self.clock.sleeps), (n - 1) * GAP)
        self.assertAlmostEqual(self.clock.now, 1000.0 + (n - 1) * GAP)

    def test_simultaneous_callers_reserve_consecutive_slots(self):
        self.clock.advance = False  # all arrive at the same instant (threads not yet woken)
        src, n = self.sources[0], 5
        for _ in range(n):
            net._throttle(src)
        expected = [k * GAP for k in range(1, n)]
        for got, want in zip(self.clock.sleeps, expected):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(sum(self.clock.sleeps), GAP * n * (n - 1) / 2)

    def test_threads_queue_without_burst(self):
        self.clock.advance = False
        src, n = self.sources[0], 8
        threads = [threading.Thread(target=net._throttle, args=(src,)) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        waits = sorted([0.0] + self.clock.sleeps)
        self.assertEqual(len(waits), n)
        for k, w in enumerate(waits):
            self.assertAlmostEqual(w, k * GAP)

    def test_idle_source_gets_no_burst_credit(self):
        src = self.sources[0]
        net._throttle(src)
        self.clock.now += 60.0  # long idle
        net._throttle(src)
        net._throttle(src)
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertAlmostEqual(self.clock.sleeps[0], GAP)

    def test_partial_wait_and_no_drift(self):
        src = self.sources[0]
        net._throttle(src)  # slot 1000.00
        self.clock.now += 0.05
        net._throttle(src)  # slot 1000.11: waits 0.06
        self.assertAlmostEqual(self.clock.sleeps[-1], 0.06)
        self.clock.now += 0.02  # the sleeper woke late at 1000.13; next slot still chains from 1000.11
        net._throttle(src)
        self.assertAlmostEqual(self.clock.now, 1000.0 + 2 * GAP)

    def test_sources_are_independent(self):
        a, b = self.sources
        net._throttle(a)
        net._throttle(b)  # another source: no wait for a's slot
        self.assertEqual(self.clock.sleeps, [])
        net._throttle(a)
        self.assertEqual(len(self.clock.sleeps), 1)
        self.assertAlmostEqual(self.clock.sleeps[0], GAP)

    def test_unlisted_source_never_waits(self):
        for _ in range(5):
            net._throttle(f"T-rl-unlisted-{next(_ids)}")
            net._throttle("T-rl-unlisted-same")
        self.assertEqual(self.clock.sleeps, [])


class Urlopen:
    def __init__(self, clock, *outcomes):
        self.clock, self.outcomes, self.at = clock, list(outcomes), []

    def __call__(self, req, timeout=None, context=None):
        self.at.append(self.clock.now)
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(out, BaseException):
            raise out
        return out


class Resp:
    headers = {"Content-Type": "text/plain"}

    def read(self, *a):
        return b"ok"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class RetryPacingTest(LimiterCase):
    def test_retries_wait_for_the_next_slot(self):
        src = self.sources[0]
        fake = Urlopen(self.clock, urllib.error.URLError("reset"), urllib.error.URLError("reset"), Resp())
        with mock.patch.object(net.urllib.request, "urlopen", fake), mock.patch.object(net, "BACKOFF_BASE", 0.01):
            self.assertEqual(net.get_bytes("https://x.test/a", src), b"ok")
        self.assertEqual(len(fake.at), 3)
        for a, b in zip(fake.at, fake.at[1:]):
            self.assertGreaterEqual(b - a + 1e-9, GAP)  # backoff (0.01, 0.02) shorter than the gap: the limiter pads
        self.assertAlmostEqual(fake.at[-1] - fake.at[0], 2 * GAP)
        self.assertEqual(net.STATS[src]["retries"], 2)

    def test_backoff_longer_than_gap_is_not_padded(self):
        src = self.sources[0]
        fake = Urlopen(self.clock, urllib.error.URLError("reset"), Resp())
        with mock.patch.object(net.urllib.request, "urlopen", fake), mock.patch.object(net, "BACKOFF_BASE", 0.5):
            net.get_bytes("https://x.test/a", src)
        self.assertEqual(self.clock.sleeps, [0.5])
        self.assertAlmostEqual(fake.at[1] - fake.at[0], 0.5)


class InvalidUrlTest(LimiterCase):
    def check(self, exc):
        src = self.sources[0]
        fake = Urlopen(self.clock, exc)
        with mock.patch.object(net.urllib.request, "urlopen", fake), self.assertRaises(net.SourceError) as cm:
            net.get_bytes(f"https://x.test/a?token={SECRET}", src)
        err = cm.exception
        self.assertIn("URL inválida", str(err))
        self.assertIsNone(err.__cause__)
        self.assertIsNone(err.__context__)
        self.assertTrue(err.__suppress_context__)
        self.assertNotIn(SECRET, "".join(traceback.format_exception(err)))
        self.assertEqual(len(fake.at), 1)  # never retried
        self.assertEqual(net.STATS[src]["last_error"], "URL inválida / invalid URL")

    def test_value_error_is_not_chained(self):
        self.check(ValueError(f"unknown url type: 'htps://x.test/a?token={SECRET}'"))

    def test_invalid_url_is_not_chained(self):
        self.check(http.client.InvalidURL(f"URL can't contain control characters. '/a?token={SECRET} x'"))

    def test_malformed_url_rejected_by_request_is_not_chained(self):
        # urllib.request.Request itself raises ValueError("unknown url type: '<whole url>'") for a URL without scheme.
        src = self.sources[0]
        fake = Urlopen(self.clock, Resp())
        for call in (lambda: net.get_bytes(f"x.test/a?token={SECRET}", src),
                     lambda: net.request_json(f"x.test/a?token={SECRET}", src),
                     lambda: net.open_stream(f"x.test/a?token={SECRET}", src)):
            with mock.patch.object(net.urllib.request, "urlopen", fake), self.assertRaises(net.SourceError) as cm:
                call()
            err = cm.exception
            self.assertIn("URL inválida", str(err))
            self.assertIsNone(err.__cause__)
            self.assertIsNone(err.__context__)
            self.assertNotIn(SECRET, "".join(traceback.format_exception(err)))
        self.assertEqual(fake.at, [])


class CachedFileMetaTest(unittest.TestCase):
    def test_meta_url_is_redacted_on_write_and_read(self):
        name = f"t-rl-{next(_ids)}.bin"
        url = f"https://api.x.test/file.csv?api_key={SECRET}&series=GDP"
        with mock.patch.object(net, "get_bytes", return_value=b"payload"):
            path, meta = net.cached_file(url, "T-rl-cache", name, ttl_seconds=3600)
        self.assertEqual(path.read_bytes(), b"payload")
        self.assertNotIn(SECRET, meta["url"])
        self.assertIn("series=GDP", meta["url"])
        meta_path = path.with_name(path.name + net.META_SUFFIX)
        self.assertNotIn(SECRET, meta_path.read_text("utf-8"))
        # A fresh hit returns the stored meta: still redacted.
        _, again = net.cached_file(url, "T-rl-cache", name, ttl_seconds=3600)
        self.assertNotIn(SECRET, again["url"])

    def test_old_meta_with_raw_url_is_redacted_when_read(self):
        folder = net.raw_root() / "t-rl-old"
        folder.mkdir(parents=True, exist_ok=True)
        meta_path = folder / ("old.bin" + net.META_SUFFIX)
        meta_path.write_text(json.dumps({"url": f"https://x.test/?token={SECRET}", "fetched_epoch": 1.0}), "utf-8")
        meta = net.read_meta(meta_path)
        self.assertNotIn(SECRET, meta["url"])


if __name__ == "__main__":
    unittest.main()
