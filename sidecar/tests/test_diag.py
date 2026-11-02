import _isolation  # noqa: F401  (must precede personalbb_worker imports)

import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from personalbb_worker import diag, docviewer, license, net, secrets

BRAPI = "brapiTok3n-abcdef"
SESSION = "sess-9f8e7d6c5b4a"


def fake_lookup(name):
    return {"BRAPI_TOKEN": (BRAPI, "credential"), license.TOKEN_SECRET: (SESSION, "credential"),
            "SEC_USER_AGENT": ("x", "env")}.get(name, ("", None))


class RedactTest(unittest.TestCase):
    def r(self, text, known=()):
        return diag.redact(text, list(known))

    def test_known_values_go_first(self):
        self.assertEqual(self.r(f"token {BRAPI} used", [BRAPI]), f"token {diag.MASK} used")

    def test_credential_shapes(self):
        cases = [
            "Authorization: Bearer abcdefghijkl.mnop",
            "apikey: sb_publishable_i935_YPx5r1gxPDUJuNb6Q",
            "key sb_secret_AbCdEf123456 here",
            "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl",
            "hash 0123456789abcdef0123456789abcdef",
            "GET /quote/PETR4?range=1mo&token=SuperSecret1",
            '{"access_token": "opaque-thing"}',
            "blob QWxhZGRpbjpvcGVuIHNlc2FtZQ0123456789abcdefXYZ0123",
        ]
        for text in cases:
            with self.subTest(text=text):
                out = self.r(text)
                self.assertIn(diag.MASK, out)
                for secret in ("abcdefghijkl", "i935", "AbCdEf123456", "eyJhbGci", "0123456789abcdef0123",
                               "SuperSecret1", "opaque-thing", "QWxhZGRpbjpv"):
                    self.assertNotIn(secret, out)

    def test_labels_and_ordinary_text_survive(self):
        self.assertEqual(self.r("GET /api/x?token=abc&n=2"), f"GET /api/x?token={diag.MASK}&n=2")
        self.assertEqual(self.r("Bearer abcdefghijkl"), f"Bearer {diag.MASK}")
        plain = ("2026-11-02 10:00:01 [shell] worker started (pid 4242) "
                 "C:\\Users\\ana\\AppData\\Local\\PersonalBB\\logs\\worker.log PETR4 14.25 BCB SGS 432")
        self.assertEqual(self.r(plain), plain)

    def test_short_values_are_not_masked_literally(self):
        with mock.patch.object(secrets, "lookup", fake_lookup):
            known = diag.secret_values()
        self.assertIn(BRAPI, known)
        self.assertIn(SESSION, known)
        self.assertIn(license.AUTH_KEY, known)
        self.assertNotIn("x", known)
        self.assertEqual(known, sorted(known, key=len, reverse=True))


class LogTailTest(unittest.TestCase):
    def test_tail_spans_rotation_and_is_bounded(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "worker.1.log").write_text("".join(f"old {i}\n" for i in range(30)), "utf-8")
            Path(d, "worker.log").write_text("".join(f"new {i}\n" for i in range(10)), "utf-8")
            lines = diag.log_tail(Path(d), lines=15).splitlines()
        self.assertEqual(len(lines), 15)
        self.assertEqual(lines[0], "old 25")
        self.assertEqual(lines[-1], "new 9")

    def test_partial_first_line_is_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "worker.log").write_text("x" * 50 + "\nwhole\n", "utf-8")
            with mock.patch.object(diag, "TAIL_BYTES", 10):
                self.assertEqual(diag.log_tail(Path(d)), "whole\n")

    def test_no_log_says_so(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIn("nenhum log", diag.log_tail(Path(d)))


class BundleTest(unittest.TestCase):
    def setUp(self):
        self.logs = tempfile.TemporaryDirectory()
        Path(self.logs.name, "worker.log").write_text(
            f"[shell] worker started\nGET /api/q?token={BRAPI} 200\nsession {SESSION}\n", "utf-8")
        patches = [mock.patch.object(secrets, "lookup", fake_lookup),
                   mock.patch.object(diag, "LOG_DIR", Path(self.logs.name)),
                   mock.patch.dict(net.STATS, {"brapi": {"calls": 3, "last_error": f"HTTP 401 for {BRAPI}"}})]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.logs.cleanup)

    def test_zip_has_every_part_and_no_secret(self):
        out = diag.h_diag({})
        self.assertIsInstance(out, docviewer.Raw)
        self.assertEqual(out.content_type, "application/zip")
        self.assertRegex(out.headers["Content-Disposition"], r'^attachment; filename="personalbb-diag-\d{8}-\d{6}\.zip"$')
        z = zipfile.ZipFile(io.BytesIO(out.body))
        self.assertEqual(set(z.namelist()), {"versions.json", "status.json", "connectors.json", "net_stats.json",
                                             "worker.log", "LEIA-ME.txt"})
        everything = "".join(z.read(n).decode("utf-8") for n in z.namelist())
        for secret in (BRAPI, SESSION, license.AUTH_KEY):
            self.assertNotIn(secret, everything)
        self.assertIn("[shell] worker started", z.read("worker.log").decode())
        self.assertEqual(json.loads(z.read("versions.json"))["worker"], diag.__version__)
        self.assertEqual(json.loads(z.read("net_stats.json"))["brapi"]["calls"], 3)
        conns = json.loads(z.read("connectors.json"))
        brapi = next(c for c in conns if c["id"] == "brapi")
        self.assertEqual((brapi["secret_name"], brapi["key_origin"]), ("BRAPI_TOKEN", "credential"))

    def test_a_failing_part_does_not_cost_the_bundle(self):
        with mock.patch.object(diag, "_status", side_effect=RuntimeError(f"boom {BRAPI}")):
            z = zipfile.ZipFile(io.BytesIO(diag.bundle()))
        status = json.loads(z.read("status.json"))
        self.assertTrue(status["error"].startswith("RuntimeError: boom"))
        self.assertNotIn(BRAPI, status["error"])

    def test_route(self):
        self.assertTrue(any(re.match(p, "/api/diag") and h is diag.h_diag for p, h in diag.ROUTES_GET))


if __name__ == "__main__":
    unittest.main()
