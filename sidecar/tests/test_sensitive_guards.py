import _isolation  # noqa: F401  (must come before personalbb_worker)
import unittest

from personalbb_worker import ai, docviewer, ql


class AskNeverReachesAccountData(unittest.TestCase):
    def test_sensitive_routes_blocked_even_with_portfolio_allowed(self):
        for path in ("/api/license/users", "/api/license/keys", "/api/vault/status", "/api/settings/sync",
                     "/api/nb", "/api/diag", "/api/backup", "/api/cache/gc"):
            self.assertIsNotNone(ai.route_allowed(path, {}, True), path)

    def test_market_routes_still_allowed(self):
        self.assertIsNone(ai.route_allowed("/api/fin/PETR4", {}, False))


class QlHidesAccountKeys(unittest.TestCase):
    def test_account_namespaces_filtered(self):
        sql = ql._kv_filter_sql()
        for glob in ("vault:*", "license:*", "session*", "settings*", "sync:*"):
            self.assertIn(glob, sql)


class XmlDocumentsAreSandboxed(unittest.TestCase):
    def test_xml_gets_sandbox_csp(self):
        sha = "a" * 64
        folder = docviewer._folder()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{sha}.xml").write_bytes(b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>x</script></svg>')
        raw = docviewer.h_raw({"base": "https://evil.example/"}, sha, "xml")
        self.assertIn("sandbox", raw.headers["Content-Security-Policy"])
        self.assertNotIn(b"<base", raw.body)


if __name__ == "__main__":
    unittest.main()
