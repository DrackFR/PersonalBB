"""Live TV (livetv.py, GET /api/tv/resolve): channel references parsed strictly (only www.youtube.com is fetched), the
live page read for status / video id / title, a short cache, and the registries (route module, ASK class never).
Network is mocked."""

from _isolation import TMP as _TMP  # noqa: F401  (must precede package import)

import unittest  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import ai_exposure, app, livetv  # noqa: E402

LIVE = ('<html><head><link rel="canonical" href="https://www.youtube.com/watch?v=abcDEF12345">'
        '<meta name="title" content="Sky News Live &amp; more"></head><body><script>'
        'var x={"videoDetails":{"isLive":true},"ownerChannelName":"Sky News"};</script></body></html>')
UPCOMING = LIVE.replace('"isLive":true', '"isUpcoming":true')
OFFLINE = ('<html><head><link rel="canonical" href="https://www.youtube.com/@SkyNews">'
           '<meta property="og:title" content="Sky News"></head></html>')


class ChannelPath(unittest.TestCase):
    def test_forms(self):
        cases = {
            "@SkyNews": "@SkyNews",
            "SkyNews": "@SkyNews",
            "  @sky.news-1 ": "@sky.news-1",
            "https://www.youtube.com/@SkyNews": "@SkyNews",
            "youtube.com/@SkyNews/streams": "@SkyNews",
            "https://m.youtube.com/@SkyNews/live": "@SkyNews",
            "https://www.youtube.com/channel/UCoMdktPbSTixAyNGwb-UYkQ": "channel/UCoMdktPbSTixAyNGwb-UYkQ",
            "https://www.youtube.com/c/SkyNews": "c/SkyNews",
            "https://www.youtube.com/user/skynews/videos": "user/skynews",
        }
        for ref, want in cases.items():
            self.assertEqual(livetv.channel_path(ref), want, ref)

    def test_refused(self):
        for ref in ("", "@a", "https://evil.example/@SkyNews", "https://www.youtube.com/watch?v=abcDEF12345",
                    "https://www.youtube.com/", "@Sky/../x", "ftp://www.youtube.com/@SkyNews", "@Sky News",
                    "https://youtube.com.evil.example/@SkyNews", "@x?y=1"):
            with self.assertRaises(ValueError, msg=ref):
                livetv.channel_path(ref)


class LivePage(unittest.TestCase):
    def test_live(self):
        d = livetv.parse_live_page(LIVE)
        self.assertEqual((d["status"], d["video_id"], d["title"], d["channel"]),
                         ("live", "abcDEF12345", "Sky News Live & more", "Sky News"))

    def test_upcoming(self):
        d = livetv.parse_live_page(UPCOMING)
        self.assertEqual((d["status"], d["video_id"]), ("upcoming", "abcDEF12345"))

    def test_offline(self):
        d = livetv.parse_live_page(OFFLINE)
        self.assertEqual((d["status"], d["video_id"], d["channel"]), ("offline", None, "Sky News"))

    def test_watch_page_of_ended_broadcast_is_offline(self):
        d = livetv.parse_live_page(LIVE.replace('"isLive":true', '"isLive":false'))
        self.assertEqual((d["status"], d["video_id"]), ("offline", None))


class Resolve(unittest.TestCase):
    def setUp(self):
        livetv._cache.clear()

    def test_fetches_only_youtube_and_caches(self):
        with mock.patch.object(livetv.net, "get_bytes", return_value=LIVE.encode()) as g:
            a = livetv.h_resolve({"ref": "https://www.youtube.com/@SkyNews"})
            b = livetv.h_resolve({"ref": "@SkyNews"})
        self.assertEqual(g.call_count, 1)
        self.assertEqual(g.call_args[0][0], "https://www.youtube.com/@SkyNews/live")
        self.assertEqual(g.call_args[0][1], "YouTube")
        self.assertEqual(a["video_id"], "abcDEF12345")
        self.assertEqual(a["channel_url"], "https://www.youtube.com/@SkyNews")
        self.assertIs(a, b)

    def test_bad_ref_never_fetches(self):
        with mock.patch.object(livetv.net, "get_bytes") as g, self.assertRaises(ValueError):
            livetv.h_resolve({"ref": "https://evil.example/@x"})
        g.assert_not_called()


class Registries(unittest.TestCase):
    def test_route_module_and_ask_class(self):
        self.assertIn("livetv", app.ROUTE_MODULES)
        self.assertEqual(ai_exposure.ROUTES["livetv"][r"^/api/tv/resolve$"], ai_exposure.NEVER)


if __name__ == "__main__":
    unittest.main()
