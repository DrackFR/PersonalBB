"""Worker answers only requests addressed to a loopback host (DNS-rebinding guard)."""

from _isolation import TMP as _TMP  # noqa: F401

import http.client
import threading
import unittest
from http.server import ThreadingHTTPServer

from personalbb_worker import app


class HostGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def status(self, host, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, "/api/health", headers={"Host": host})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_loopback_names_allowed(self):
        for h in (f"127.0.0.1:{self.port}", f"localhost:{self.port}", "localhost", f"[::1]:{self.port}", "127.0.0.1:1420"):
            self.assertNotEqual(self.status(h), 403, h)

    def test_rebound_domain_refused(self):
        for h in ("evil.example", "evil.example:18100", "127.0.0.1.evil.example", ""):
            self.assertEqual(self.status(h), 403, h)
        self.assertEqual(self.status("evil.example", "POST"), 403)


if __name__ == "__main__":
    unittest.main()
