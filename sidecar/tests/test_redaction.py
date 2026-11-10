"""redaction: keyed URL parameters, user-info passwords, JWT and bearer masking, diag's re-export, and the worker's
request log (Handler.log_message) masking keyed query strings while keeping its skip rules."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede personalbb_worker imports)

import ast
import http.server
import unittest
from pathlib import Path
from unittest import mock

from personalbb_worker import app, config, diag, redaction
from personalbb_worker.redaction import MASK, redact, redact_url

SECRET = "S3cr3tT0kenValue"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"


class RedactUrlTest(unittest.TestCase):
    def test_keyed_params_are_masked(self):
        for name in ("token", "apikey", "api_key", "key", "access_token", "password", "secret", "sig", "UserID",
                     "registrationkey", "X-Amz-Signature", "client_secret", "APIKEY", "Token"):
            with self.subTest(name=name):
                out = redact_url(f"https://x.test/v1/data?series=GDP&{name}={SECRET}&n=2")
                self.assertEqual(out, f"https://x.test/v1/data?series=GDP&{name}={MASK}&n=2")

    def test_first_param_semicolon_and_fragment(self):
        self.assertEqual(redact_url(f"https://x.test/?token={SECRET}"), f"https://x.test/?token={MASK}")
        self.assertEqual(redact_url(f"https://x.test/?a=1;api_key={SECRET}#frag"),
                         f"https://x.test/?a=1;api_key={MASK}#frag")

    def test_every_occurrence(self):
        out = redact_url(f"https://x.test/?token={SECRET}&apikey={SECRET}2&token={SECRET}3")
        self.assertNotIn(SECRET, out)
        self.assertEqual(out.count(MASK), 3)

    def test_other_params_and_lookalike_names_are_kept(self):
        for url in ("https://x.test/a?monkey=1&keyword=2&tokens=3&n=4", "https://x.test/path/token/key", "plain text",
                    "https://x.test/a?series_key_id=7", ""):
            with self.subTest(url=url):
                self.assertEqual(redact_url(url), url)

    def test_userinfo_password(self):
        self.assertEqual(redact_url(f"https://user:{SECRET}@x.test/a?n=1"), f"https://user:{MASK}@x.test/a?n=1")
        self.assertEqual(redact_url("https://x.test:8443/a"), "https://x.test:8443/a")

    def test_request_line(self):
        line = f"GET /api/x?symbol=PETR4&api_key={SECRET} HTTP/1.1"
        self.assertEqual(redact_url(line), f"GET /api/x?symbol=PETR4&api_key={MASK} HTTP/1.1")

    def test_none_and_paths(self):
        self.assertIsNone(redact_url(None))
        self.assertEqual(redact_url(Path("a") / "b.csv"), str(Path("a") / "b.csv"))


class RedactTest(unittest.TestCase):
    def test_jwt_and_bearer(self):
        self.assertEqual(redact(f"session {JWT} ok", []), f"session {MASK} ok")
        self.assertEqual(redact(f"Authorization: Bearer {SECRET}", []).count(SECRET), 0)
        self.assertEqual(redact(f"bearer {SECRET}", []), f"bearer {MASK}")

    def test_known_values_and_query_params(self):
        self.assertEqual(redact(f"saw {SECRET} here", [SECRET]), f"saw {MASK} here")
        self.assertEqual(redact(f"GET /x?UserID={SECRET}&n=1", []), f"GET /x?UserID={MASK}&n=1")
        self.assertEqual(redact("nothing to hide", ["", "zz"]), "nothing to hide")  # an empty value masks nothing

    def test_diag_reexports_the_same_core(self):
        self.assertIs(diag.redact, redaction.redact)
        self.assertEqual(diag.MASK, redaction.MASK)
        self.assertTrue(callable(diag.secret_values))

    def test_leaf_module(self):
        tree = ast.parse(Path(redaction.__file__).read_text("utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual(imported, {"os", "re"})
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)])


class LogMessageTest(unittest.TestCase):
    def handler(self, path: str):
        h = app.Handler.__new__(app.Handler)  # no socket: only the attributes log_message reads
        h.path = path
        h.requestline = f"GET {path} HTTP/1.1"
        return h

    def log(self, path: str, mode: str = "live"):
        calls = []
        with mock.patch.object(http.server.BaseHTTPRequestHandler, "log_message",
                               lambda self, fmt, *args: calls.append(fmt % args)), \
                mock.patch.object(config, "MODE", mode):
            h = self.handler(path)
            h.log_message('"%s" %s %s', h.requestline, "200", "-")
            h.log_message("code %d, message %s", 400, f"Bad request syntax ('{h.requestline}')")
        return calls

    def test_keyed_query_is_masked(self):
        calls = self.log(f"/api/sec/filings?cik=320193&token={SECRET}&api_key={SECRET}")
        self.assertEqual(len(calls), 2)
        for line in calls:
            self.assertNotIn(SECRET, line)
            self.assertIn("cik=320193", line)
        self.assertIn(f"token={MASK}", calls[0])
        self.assertIn("code 400", calls[1])

    def test_skip_rules_kept(self):
        self.assertEqual(self.log("/api/health"), [])
        self.assertEqual(self.log("/api/quote?ticker=X", mode="fixtures"), [])
        self.assertEqual(self.log("/api/quote?ticker=X"), ['"GET /api/quote?ticker=X HTTP/1.1" 200 -',
                                                            "code 400, message Bad request syntax "
                                                            "('GET /api/quote?ticker=X HTTP/1.1')"])


if __name__ == "__main__":
    unittest.main()
