"""net: retries with backoff and Retry-After, idempotent-only POST retries, per-source circuit breaker, stats and the
monthly request counter (no network: urlopen is replaced)."""

import _isolation  # noqa: F401

import http.client
import io
import itertools
import sqlite3
import ssl
import time
import unittest
import urllib.error
from email.utils import formatdate
from unittest import mock

from personalbb_worker import net, store

_ids = itertools.count()


def http_error(code: int, headers: dict | None = None, body: bytes = b"") -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://x.test/?token=SECRET", code, "err", headers or {}, io.BytesIO(body))


class Resp:
    def __init__(self, body: bytes = b'{"ok": true}', headers: dict | None = None):
        self._body, self.headers = body, headers or {"Content-Type": "application/json"}

    def read(self, *a):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Urlopen:
    """Plays a script of outcomes (exceptions are raised, anything else is returned) and records the requests."""

    def __init__(self, *outcomes):
        self.outcomes, self.requests = list(outcomes), []

    def __call__(self, req, timeout=None, context=None):
        self.requests.append(req)
        out = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(out, BaseException):
            raise out
        return out


class NetCase(unittest.TestCase):
    def setUp(self):
        self.source = f"T-net-{next(_ids)}"
        self.sleeps = []
        for p in (mock.patch.object(net, "_sleep", self.sleeps.append),
                  mock.patch.object(net.random, "uniform", side_effect=lambda a, b: b)):
            p.start()
            self.addCleanup(p.stop)

    def opener(self, *outcomes) -> Urlopen:
        fake = Urlopen(*outcomes)
        p = mock.patch.object(net.urllib.request, "urlopen", fake)
        p.start()
        self.addCleanup(p.stop)
        return fake

    def stats(self) -> dict:
        return net.STATS[self.source]


class RetryTest(NetCase):
    def test_network_error_then_success_is_one_call(self):
        fake = self.opener(urllib.error.URLError("reset"), Resp(b"hello"))
        self.assertEqual(net.get_bytes("https://x.test/a", self.source), b"hello")
        self.assertEqual(len(fake.requests), 2)
        s = self.stats()
        self.assertEqual((s["calls"], s["errors"], s["retries"]), (1, 0, 1))
        self.assertEqual(self.sleeps, [net.BACKOFF_BASE])  # jitter factor pinned to its upper bound

    def test_transient_statuses_retried_twice_with_exponential_backoff(self):
        for code in sorted(net.RETRY_STATUSES):
            with self.subTest(code=code):
                self.source = f"T-net-{next(_ids)}"
                self.sleeps.clear()
                fake = self.opener(http_error(code))
                with self.assertRaises(net.SourceError) as cm:
                    net.get_bytes("https://x.test/a", self.source)
                self.assertEqual(cm.exception.status, code)
                self.assertEqual(len(fake.requests), 1 + net.MAX_RETRIES)
                self.assertEqual(self.sleeps, [net.BACKOFF_BASE, 2 * net.BACKOFF_BASE])
                s = self.stats()
                self.assertEqual((s["calls"], s["errors"], s["retries"], s["last_error"]), (1, 1, 2, f"HTTP {code}"))

    def test_jitter_stays_within_half_to_full_backoff(self):
        with mock.patch.object(net.random, "uniform", wraps=lambda a, b: a) as u:
            self.assertEqual(net._retry_delay(1, None, net._monotonic()), net.BACKOFF_BASE)
        u.assert_called_with(0.5, 1.0)

    def test_client_errors_not_retried(self):
        fake = self.opener(http_error(404, body=b'{"message": "ticker not found"}'))
        with self.assertRaises(net.SourceError) as cm:
            net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(cm.exception.detail, "ticker not found")
        self.assertNotIn("SECRET", str(cm.exception))

    def test_retry_after_honoured(self):
        self.opener(http_error(429, {"Retry-After": "3"}), Resp())
        net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(self.sleeps, [3.0])

    def test_retry_after_as_http_date(self):
        when = formatdate(time.time() + 5, usegmt=True)
        self.assertAlmostEqual(net._retry_after({"Retry-After": when}), 5, delta=1.5)
        self.assertEqual(net._retry_after({"Retry-After": formatdate(time.time() - 60, usegmt=True)}), 0.0)
        self.assertIsNone(net._retry_after({"Retry-After": "soon"}))

    def test_retry_after_beyond_cap_is_not_retried(self):
        fake = self.opener(http_error(429, {"Retry-After": str(net.RETRY_AFTER_CAP + 1)}))
        with self.assertRaises(net.SourceError) as cm:
            net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(cm.exception.retry_after, net.RETRY_AFTER_CAP + 1)
        self.assertEqual(self.sleeps, [])

    def test_slow_failure_is_not_repeated(self):
        clock = iter([0.0, net.RETRY_BUDGET + 1, net.RETRY_BUDGET + 1])
        fake = self.opener(TimeoutError("timed out"))
        with mock.patch.object(net, "_monotonic", lambda: next(clock)), self.assertRaises(net.SourceError):
            net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(len(fake.requests), 1)

    def test_post_retried_only_when_idempotent(self):
        fake = self.opener(http_error(503))
        with self.assertRaises(net.SourceError):
            net.request_json("https://x.test/rpc", self.source, json_body={"a": 1})
        self.assertEqual(len(fake.requests), 1)
        fake = self.opener(http_error(503), Resp(b'{"rows": []}'))
        self.assertEqual(net.post_json("https://x.test/q", {}, self.source, idempotent=True), {"rows": []})
        self.assertEqual(len(fake.requests), 2)

    def test_get_json_request_retried_and_headers_lowercased(self):
        self.opener(urllib.error.URLError("dns"), Resp(b'{"v": 1}', {"X-Quota-Left": "9"}))
        out, headers = net.request_json("https://x.test/j", self.source)
        self.assertEqual((out, headers["x-quota-left"]), ({"v": 1}, "9"))

    def test_stream_never_retried(self):
        fake = self.opener(http_error(503))
        with self.assertRaises(net.SourceError):
            net.open_stream("https://x.test/s", self.source, json_body={})
        self.assertEqual(len(fake.requests), 1)

    def test_body_read_failure_retried(self):
        class Broken(Resp):
            def read(self, *a):
                raise ConnectionResetError("reset mid-body")
        self.opener(Broken(), Resp(b"ok"))
        self.assertEqual(net.get_bytes("https://x.test/a", self.source), b"ok")
        self.assertEqual(self.stats()["retries"], 1)

    def test_fixtures_mode_stays_offline(self):
        fake = self.opener(Resp())
        with mock.patch.object(net.config, "MODE", "fixtures"), self.assertRaises(net.SourceError):
            net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(fake.requests, [])


class BreakerTest(NetCase):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        p = mock.patch.object(net, "_monotonic", lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def fail(self, times: int) -> None:
        for _ in range(times):
            with self.assertRaises(net.SourceError):
                net.get_bytes("https://x.test/a", self.source)

    def test_opens_after_threshold_and_fails_fast(self):
        fake = self.opener(urllib.error.URLError("down"))
        self.fail(net.BREAKER_THRESHOLD - 1)
        self.assertEqual(self.stats()["circuit"], "closed")
        self.fail(1)
        s = self.stats()
        self.assertEqual((s["circuit"], s["failures_in_row"]), ("open", net.BREAKER_THRESHOLD))
        self.assertIsNotNone(s["circuit_open_until"])
        sent = len(fake.requests)
        with self.assertRaises(net.SourceError) as cm:
            net.get_bytes("https://x.test/a", self.source)
        self.assertIn(net.UNAVAILABLE, str(cm.exception))
        self.assertEqual(cm.exception.retry_after, net.BREAKER_COOLDOWN)
        self.assertEqual(len(fake.requests), sent)  # no network while open
        self.assertEqual((s["short_circuited"], s["calls"]), (1, net.BREAKER_THRESHOLD))

    def test_probe_success_closes(self):
        fake = self.opener(urllib.error.URLError("down"))
        self.fail(net.BREAKER_THRESHOLD)
        self.now += net.BREAKER_COOLDOWN
        fake.outcomes = [Resp(b"back")]
        self.assertEqual(net.get_bytes("https://x.test/a", self.source), b"back")
        s = self.stats()
        self.assertEqual((s["circuit"], s["failures_in_row"], s["circuit_open_until"]), ("closed", 0, None))

    def test_probe_failure_reopens_and_only_one_probe_runs(self):
        fake = self.opener(urllib.error.URLError("down"))
        self.fail(net.BREAKER_THRESHOLD)
        self.now += net.BREAKER_COOLDOWN
        sent = len(fake.requests)

        def probe_sees_concurrent_call(req, timeout=None, context=None):
            fake.requests.append(req)
            with self.assertRaises(net.SourceError) as cm:  # a second request while the probe is in flight
                net.get_bytes("https://x.test/b", self.source)
            self.assertIn(net.UNAVAILABLE, str(cm.exception))
            raise urllib.error.URLError("still down")

        with mock.patch.object(net.urllib.request, "urlopen", probe_sees_concurrent_call):
            self.fail(1)
        self.assertEqual(len(fake.requests), sent + 1 + net.MAX_RETRIES)
        self.assertEqual(self.stats()["circuit"], "open")
        with self.assertRaises(net.SourceError):  # open again for a full cooldown
            net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(len(fake.requests), sent + 1 + net.MAX_RETRIES)

    def test_client_error_resets_the_streak(self):
        fake = self.opener(urllib.error.URLError("down"))
        self.fail(net.BREAKER_THRESHOLD - 1)
        fake.outcomes = [http_error(404)]
        self.fail(1)
        self.assertEqual(self.stats()["failures_in_row"], 0)
        fake.outcomes = [urllib.error.URLError("down")]
        self.fail(1)
        self.assertEqual(self.stats()["circuit"], "closed")

    def test_unexpected_exception_releases_the_probe(self):
        fake = self.opener(urllib.error.URLError("down"))
        self.fail(net.BREAKER_THRESHOLD)
        self.now += net.BREAKER_COOLDOWN
        fake.outcomes = [RuntimeError("boom")]
        with self.assertRaises(RuntimeError):
            net.get_bytes("https://x.test/a", self.source)
        fake.outcomes = [Resp(b"ok")]
        self.assertEqual(net.get_bytes("https://x.test/a", self.source), b"ok")  # the next call may probe
        self.assertEqual(self.stats()["circuit"], "closed")

    def test_invalid_url_never_leaks_and_is_not_retried(self):
        url = "http://127.0.0.1:9/api/quote/PETR4 X?token=SECRET123"
        for exc in (http.client.InvalidURL(f"URL can't contain control characters. {url!r}"),
                    ValueError(f"unknown url type: {url!r}")):
            fake = self.opener(exc)
            with self.assertRaises(net.SourceError) as cm:
                net.get_bytes(url, self.source)
            self.assertEqual(str(cm.exception), f"{self.source}: URL inválida / invalid URL")
            self.assertNotIn("SECRET", str(cm.exception) + str(self.stats()["last_error"]))
            self.assertEqual(len(fake.requests), 1)
        self.assertEqual(self.sleeps, [])
        self.assertEqual((self.stats()["retries"], self.stats()["failures_in_row"]), (0, 0))

    def test_certificate_failure_is_not_retried_nor_counted_by_the_breaker(self):
        fake = self.opener(urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed")))
        for _ in range(net.BREAKER_THRESHOLD):
            with self.assertRaises(net.SourceError) as cm:
                net.get_bytes("https://x.test/a", self.source)
            self.assertIn("certificado TLS inválido", str(cm.exception))
        self.assertEqual(len(fake.requests), net.BREAKER_THRESHOLD)
        self.assertEqual((self.stats()["circuit"], self.stats()["failures_in_row"]), ("closed", 0))

    def test_server_errors_open_the_circuit_client_errors_do_not(self):
        self.opener(http_error(500))
        self.fail(net.BREAKER_THRESHOLD)
        self.assertEqual(self.stats()["circuit"], "open")
        self.assertEqual(self.sleeps, [])  # a 500 is not retried, only counted
        self.now += net.BREAKER_COOLDOWN
        self.opener(http_error(500))
        self.fail(1)  # the half-open probe failed: open again
        self.assertEqual(self.stats()["circuit"], "open")
        self.now += net.BREAKER_COOLDOWN
        self.opener(http_error(501))
        self.fail(1)
        self.assertEqual((self.stats()["circuit"], self.stats()["failures_in_row"]), ("closed", 0))


class QuotaTest(NetCase):
    def requests_for(self, provider: str) -> int:
        return net.quota_usage().get(provider, {}).get("requests", 0)

    def test_brapi_endpoints_share_one_counter(self):
        self.assertEqual(net.quota_provider("brapi Pro (FII)"), "brapi")
        self.assertEqual(net.quota_provider("brapi (lista de ativos)"), "brapi")
        self.assertEqual(net.quota_provider("CVM"), "CVM")
        before = self.requests_for("brapi")
        self.opener(Resp(b"{}"))
        net.get_bytes("https://brapi.test/q", "brapi")
        net.get_bytes("https://brapi.test/f", "brapi Pro (FII)")
        self.assertEqual(self.requests_for("brapi"), before + 2)
        self.assertTrue(net.flush_side_writes())
        self.assertEqual(self.requests_for("brapi"), before + 2)  # written once: not also counted as pending
        row = store.kv_get(f"quota:brapi:{time.strftime('%Y-%m')}")
        self.assertEqual(int(row), before + 2)
        usage = net.quota_usage()["brapi"]
        self.assertEqual((usage["month"], usage["limit"]), (time.strftime("%Y-%m"), net.QUOTA_LIMITS["brapi"]))

    def test_every_response_counts_but_unanswered_tries_do_not(self):
        self.opener(urllib.error.URLError("down"), http_error(503), Resp())
        net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(self.requests_for(self.source), 2)

    def test_busy_database_never_slows_a_request(self):
        self.assertTrue(net.flush_side_writes())
        blocker = sqlite3.connect(store._DB_PATH, timeout=0)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN IMMEDIATE")  # another writer holds the database (an ingest, VACUUM)
        self.opener(Resp())
        started = time.monotonic()
        net.get_bytes("https://x.test/a", self.source)
        self.assertEqual(self.requests_for(self.source), 1)  # served from the pending counts
        self.assertFalse(net.flush_side_writes())
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertIn(f"quota:{self.source}:{time.strftime('%Y-%m')}", net._quota.pending())
        blocker.rollback()
        self.assertTrue(net.flush_side_writes())
        self.assertEqual(net._quota.pending(), {})
        self.assertEqual(self.requests_for(self.source), 1)

    def test_other_months_kept_apart(self):
        store.kv_set(f"quota:{self.source}:1999-01", "7")
        self.assertEqual(net.quota_usage("1999-01")[self.source]["requests"], 7)
        self.assertNotIn(self.source, net.quota_usage())


if __name__ == "__main__":
    unittest.main()
