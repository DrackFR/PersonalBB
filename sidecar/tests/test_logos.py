"""Company logos (logos.py, GET /api/logo/<ticker>): URL only from cached brapi payloads and only on brapi's icon host,
bytes sniffed and SVG refused when it could run or reach anything, raw-cache storage, negative cache, 404 for
everything else, fixtures mode offline, and the registries (route module, ASK class never). Network is mocked."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import json  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai_exposure, app, config, logos, net, store  # noqa: E402
from personalbb_worker.docviewer import Raw  # noqa: E402
from personalbb_worker.net import SourceError  # noqa: E402
from personalbb_worker.sources import brapi_pro  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40
WEBP = b"RIFF\x20\0\0\0WEBPVP8 " + b"\0" * 20
SVG = (b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
       b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n<svg xmlns="http://www.w3.org/2000/svg" '
       b'xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10"><defs><linearGradient id="g"/></defs>'
       b'<rect width="10" height="10" fill="url(#g)" style="opacity:.9"/><use xlink:href="#g"/></svg>')
URL = "https://icons.brapi.dev/icons/PETR4.svg"


def reset():
    logos._misses.clear()
    logos._list.update(urls={}, ingested_at=None, failed_at=0.0)
    conn = brapi_pro._db()
    conn.execute("DELETE FROM brapi_pro_quote")
    conn.execute("DELETE FROM brapi_pro_list")
    conn.commit()
    folder = net.raw_root() / "brapi_logos"
    if folder.is_dir():
        for p in folder.iterdir():
            p.unlink()


def cache_list(stocks):
    conn = brapi_pro._db()
    conn.execute("INSERT OR REPLACE INTO brapi_pro_list VALUES ('stocks',?,?,?,?)",
                 (json.dumps(stocks), time.time(), brapi_pro.LIST_SOURCE, "2026-11-11T00:00:00+00:00"))
    conn.commit()


def cache_quote(ticker, logourl):
    conn = brapi_pro._db()
    conn.execute("INSERT OR REPLACE INTO brapi_pro_quote VALUES (?,?,?,?,?,?)",
                 (ticker, "summaryProfile", json.dumps({"symbol": ticker, "logourl": logourl}), time.time(),
                  brapi_pro.SOURCE, "2026-11-11T00:00:00+00:00"))
    conn.commit()


class ImageTypeTest(unittest.TestCase):
    def test_accepted_types(self):
        self.assertEqual(logos.image_type(PNG), "image/png")
        self.assertEqual(logos.image_type(WEBP), "image/webp")
        self.assertEqual(logos.image_type(SVG), "image/svg+xml")
        self.assertEqual(logos.image_type(b"\xef\xbb\xbf  <svg viewBox='0 0 1 1'><path d='M0 0'/></svg>"), "image/svg+xml")

    def test_refused(self):
        bad = [
            b"", b"GIF89a....", b"<html><body>404</body></html>", b'{"error": "not found"}',
            b"<svg><script>alert(1)</script></svg>", b'<svg onload="alert(1)"></svg>',
            b'<svg><a href="javascript:alert(1)"><rect/></a></svg>', b"<svg><foreignObject><div/></foreignObject></svg>",
            b'<svg><image href="https://tracker.example/x.png"/></svg>', b'<svg><use xlink:href="other.svg#a"/></svg>',
            b'<svg><image href="data:image/svg+xml;base64,AAAA"/></svg>',
            b'<svg><rect style="fill:url(https://x.example/a)"/></svg>', b"<svg><style>@import 'x.css';</style></svg>",
            b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "b">]><svg>&a;</svg>',
            b"<svg>" + b" " * logos.MAX_BYTES + b"</svg>", b"<svg>\xff\xfe</svg>",
        ]
        for data in bad:
            self.assertIsNone(logos.image_type(data), data[:60])

    def test_raster_data_uri_allowed(self):
        self.assertEqual(logos.image_type(b'<svg><image href="data:image/png;base64,AAAA"/></svg>'), "image/svg+xml")


class UrlTest(unittest.TestCase):
    def test_only_https_on_the_icon_host(self):
        self.assertTrue(logos.allowed_url(URL))
        for u in ("http://icons.brapi.dev/icons/PETR4.svg", "https://evil.example/PETR4.svg",
                  "https://icons.brapi.dev.evil.example/x.svg", "https://user@icons.brapi.dev/x.svg",
                  "https://icons.brapi.dev:8443/x.svg", "", None, 12, "file:///C:/x.svg"):
            self.assertFalse(logos.allowed_url(u), u)


class GetLogoTest(unittest.TestCase):
    def setUp(self):
        self._p = mock.patch.object(config, "MODE", "live")
        self._p.start()
        reset()

    def tearDown(self):
        self._p.stop()
        reset()

    def test_non_b3_ticker_is_a_plain_404_without_lookup(self):
        with mock.patch.object(brapi_pro, "quote_list", side_effect=AssertionError("lookup")), \
                mock.patch.object(net, "get_bytes", side_effect=AssertionError("network")):
            for t in ("AAPL", "^BVSP", "BTC-USD", "PETR", "../../x"):
                with self.assertRaises(logos.NoLogo) as cm:
                    logos.get_logo(t)
                self.assertEqual(cm.exception.status, 404)
                self.assertIs(cm.exception.payload["logo"], False)

    def test_url_from_the_asset_list_then_raw_cache(self):
        cache_list([{"stock": "PETR4", "logo": URL}, {"stock": "VALE3", "logo": "https://icons.brapi.dev/icons/VALE3.svg"}])
        with mock.patch.object(net, "get_bytes", return_value=SVG) as g:
            data, ctype = logos.get_logo("petr4")
            self.assertEqual((data, ctype), (SVG, "image/svg+xml"))
            self.assertEqual(g.call_args[0][:2], (URL, logos.SOURCE))
            logos.get_logo("PETR4.SA")  # cached file: no second request
            self.assertEqual(g.call_count, 1)
        path = net.raw_root() / "brapi_logos" / "PETR4.logo"
        self.assertTrue(path.exists())
        meta = net.read_meta(path.with_name(path.name + net.META_SUFFIX))
        self.assertEqual(meta["ttl"], logos.TTL)

    def test_url_from_a_cached_pro_quote_wins(self):
        cache_quote("ITUB4", "https://icons.brapi.dev/icons/ITUB4.svg")
        with mock.patch.object(brapi_pro, "quote_list", side_effect=AssertionError("list not needed")), \
                mock.patch.object(net, "get_bytes", return_value=PNG) as g:
            self.assertEqual(logos.get_logo("ITUB4")[1], "image/png")
        self.assertEqual(g.call_args[0][0], "https://icons.brapi.dev/icons/ITUB4.svg")

    def test_foreign_host_in_the_payload_is_never_fetched(self):
        cache_list([{"stock": "EVIL3", "logo": "https://evil.example/EVIL3.svg"}])
        with mock.patch.object(net, "get_bytes", side_effect=AssertionError("network")):
            with self.assertRaises(logos.NoLogo):
                logos.get_logo("EVIL3")

    def test_miss_is_remembered(self):
        cache_list([{"stock": "PETR4", "logo": URL}])
        with mock.patch.object(net, "get_bytes", side_effect=SourceError(logos.SOURCE, "HTTP 404", 404)) as g:
            for _ in range(3):
                with self.assertRaises(logos.NoLogo):
                    logos.get_logo("PETR4")
            self.assertEqual(g.call_count, 1)
        self.assertGreater(logos._misses["PETR4"], time.time() + logos.MISS_TTL - 60)

    def test_unknown_ticker_and_list_failure(self):
        cache_list([{"stock": "PETR4", "logo": URL}])
        with self.assertRaises(logos.NoLogo):
            logos.get_logo("ZZZZ3")
        reset()
        with mock.patch.object(brapi_pro, "quote_list", side_effect=SourceError("brapi", "HTTP 500", 500)) as ql:
            for t in ("AAAA3", "BBBB3"):
                with self.assertRaises(logos.NoLogo):
                    logos.get_logo(t)
            self.assertEqual(ql.call_count, 1)  # the failed list is not refetched for FAIL_TTL

    def test_refused_bytes_are_dropped_from_the_cache(self):
        cache_list([{"stock": "PETR4", "logo": URL}])
        with mock.patch.object(net, "get_bytes", return_value=b"<svg onload='x()'/>"):
            with self.assertRaises(logos.NoLogo):
                logos.get_logo("PETR4")
        self.assertFalse((net.raw_root() / "brapi_logos" / "PETR4.logo").exists())

    def test_fixtures_mode_makes_no_request(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(net, "get_json", side_effect=AssertionError("network")), \
                mock.patch.object(net, "get_bytes", side_effect=AssertionError("network")):
            with self.assertRaises(logos.NoLogo):
                logos.get_logo("PETR4")
        reset()
        cache_list([{"stock": "PETR4", "logo": URL}])
        with mock.patch.object(config, "MODE", "fixtures"):  # net refuses offline: no request leaves
            with self.assertRaises(logos.NoLogo):
                logos.get_logo("PETR4")

    def test_handler_headers(self):
        cache_list([{"stock": "PETR4", "logo": URL}])
        with mock.patch.object(net, "get_bytes", return_value=SVG):
            out = logos.h_logo({}, "PETR4")
        self.assertIsInstance(out, Raw)
        self.assertEqual(out.content_type, "image/svg+xml")
        self.assertEqual(out.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(out.headers["Content-Security-Policy"], "default-src 'none'; style-src 'unsafe-inline'")


class AssetListKeepsLogoTest(unittest.TestCase):
    def setUp(self):
        self._p = [mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "BRAPI_TOKEN", "")]
        for p in self._p:
            p.start()
        reset()

    def tearDown(self):
        for p in self._p:
            p.stop()
        reset()

    def test_quote_list_keeps_the_logo_field(self):
        page = {"stocks": [{"stock": "PETR4", "name": "PETROBRAS", "logo": URL, "sector": "Energy Minerals"}],
                "hasNextPage": False}
        with mock.patch.object(net, "get_json", return_value=page):
            lst = brapi_pro.quote_list()
        self.assertEqual(lst["stocks"][0]["logo"], URL)
        self.assertEqual(json.loads(store.one("SELECT payload_json FROM brapi_pro_list")["payload_json"])[0]["logo"], URL)


class RegistryTest(unittest.TestCase):
    PATTERN = r"^/api/logo/([A-Za-z0-9.\-]+)$"

    def test_route_registered_and_never_for_ask(self):
        self.assertIn("logos", app.ROUTE_MODULES)
        hit = app._match("GET", app.ROUTES_GET, "/api/logo/PETR4")
        self.assertIsNotNone(hit)
        self.assertIs(hit[0], logos.h_logo)
        self.assertEqual(ai_exposure.route_class(self.PATTERN), ai_exposure.NEVER)


if __name__ == "__main__":
    unittest.main()
