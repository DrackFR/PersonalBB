"""Story pictures for TOP's Spotlight (and BRIEF's hero image): the feed's own picture is read from the RSS item
(media:content / media:thumbnail / an image enclosure / the first <img>), stored beside the item (bi_item.image_url,
news_item_image), flagged as `image` on /api/top stories, chosen for `spotlight`, and served by key only through
GET /api/newsimg (no URL from the request, https only, images only, size-capped, cached). Also: the Src codes of TOP
name one publisher each. Offline: the fetch is mocked."""

import _isolation  # noqa: F401  (temp state/data dirs before importing the worker)

import email.message
import http.client
import http.server
import socket
import threading
import time
import unittest
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import bi_feed, net, newsfeed, newspages, store
from personalbb_worker.docviewer import Raw
from personalbb_worker.sources import research_feeds as rf

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200

BBC_ITEM = """<item><title><![CDATA[Shares slide as rates bite]]></title><link>https://www.bbc.co.uk/news/articles/c1</link>
<description><![CDATA[Markets fall.]]></description>
<media:thumbnail width="240" height="135" url="https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg"/></item>"""

GUARDIAN_ITEM = """<item><title>Bank profits rise</title><link>https://www.theguardian.com/business/2026/dec/02/bank</link>
<media:content width="140" url="https://i.guim.co.uk/img/media/small.jpg?width=140&amp;s=1"><media:credit scheme="urn:ebu">Photo</media:credit></media:content>
<media:content width="460" url="https://i.guim.co.uk/img/media/big.jpg?width=460&amp;s=2"/></item>"""

ENCLOSURE_ITEM = """<item><title>Coin rally</title><link>https://www.scmp.com/x</link>
<enclosure url="https://cdn.example.com/podcast.mp3" type="audio/mpeg" length="1"/>
<enclosure url="https://img.example.com/coin.png" type="image/png" length="1"/></item>"""

WORDPRESS_ITEM = """<item><title>Ibovespa sobe</title><link>https://www.infomoney.com.br/mercados/ibov</link>
<description><![CDATA[<img width="1" height="1" src="https://pixel.example.com/t.gif" /><p><img src="https://www.infomoney.com.br/wp-content/uploads/foto.jpg" alt="x" /></p>
O índice subiu.]]></description></item>"""

NO_IMAGE_ITEM = """<item><title>Plain</title><link>https://example.com/plain</link><description>Text only.</description>
<media:content url="http://insecure.example.com/a.jpg" medium="image"/></item>"""


def _rss(*items: str) -> str:
    return ('<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel><title>x</title>'
            + "".join(items) + "</channel></rss>")


def _rfc(h: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%a, %d %b %Y %H:%M:%S +0000")


def _story(key, publisher="CNBC", group="press", hours=1.0, image=True, score=5.0, outlets=1):
    at = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    return {"key": key, "publisher": publisher, "group": group, "image": image, "latest": at, "published_at": at, "outlets": outlets,
            "rank": {"score": score, "parts": {}}}


class ImageOfTest(unittest.TestCase):
    def test_media_thumbnail(self):
        self.assertEqual(rf.image_of(BBC_ITEM), "https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg")

    def test_widest_media_content_unescaped(self):
        self.assertEqual(rf.image_of(GUARDIAN_ITEM), "https://i.guim.co.uk/img/media/big.jpg?width=460&s=2")

    def test_image_enclosure_not_audio(self):
        self.assertEqual(rf.image_of(ENCLOSURE_ITEM), "https://img.example.com/coin.png")

    def test_first_img_skips_tracking_pixels(self):
        self.assertEqual(rf.image_of(WORDPRESS_ITEM), "https://www.infomoney.com.br/wp-content/uploads/foto.jpg")

    def test_https_only_and_none(self):
        self.assertIsNone(rf.image_of(NO_IMAGE_ITEM))
        self.assertIsNone(rf.image_of("<item><title>x</title></item>"))
        self.assertIsNone(rf.image_of('<item><media:content url="javascript:alert(1)" medium="image"/></item>'))

    def test_parse_rss_and_press_keep_the_picture(self):
        feed = newspages.WORLD_BY_ID["w_bbc_biz"]
        rows = rf.parse(feed, _rss(BBC_ITEM.replace("</item>", f"<pubDate>{_rfc(1)}</pubDate></item>"), NO_IMAGE_ITEM), datetime.now(timezone.utc))
        by = {r["title"]: r for r in rows}
        self.assertEqual(by["Shares slide as rates bite"]["image"], "https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg")
        self.assertIsNone(by["Plain"]["image"])
        press = newsfeed.parse_press("infomoney", _rss(WORDPRESS_ITEM.replace("</item>", f"<pubDate>{_rfc(1)}</pubDate></item>")))
        self.assertEqual(press[0]["image"], "https://www.infomoney.com.br/wp-content/uploads/foto.jpg")
        self.assertNotIn("img", press[0]["summary"] or "")
        self.assertIn("subiu", press[0]["summary"])


class StoredPicturesTest(unittest.TestCase):
    """bi_item.image_url and news_item_image; the img flag on the stories; the route by key."""

    KEYS: list = []

    @classmethod
    def setUpClass(cls):
        conn = bi_feed._db()
        newsfeed._db()
        feed = newspages.WORLD_BY_ID["w_bbc_biz"]
        rows = rf.parse(feed, _rss(BBC_ITEM.replace("</item>", f"<pubDate>{_rfc(1)}</pubDate></item>"),
                                   NO_IMAGE_ITEM.replace("</item>", f"<pubDate>{_rfc(2)}</pubDate></item>")), datetime.now(timezone.utc))
        bi_feed.save_rows(feed, rows, None)
        cls.with_img = next(r["key"] for r in rows if r["image"])
        cls.without = next(r["key"] for r in rows if not r["image"])
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT OR REPLACE INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, tickers, cluster_key) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?)", ("infomoney:t1", "infomoney", None, "Ibovespa sobe", "https://www.infomoney.com.br/a", None, now, now, "[]", "[]", "infomoney:t1"))
        conn.execute("INSERT OR REPLACE INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, tickers, cluster_key) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?)", ("g1:t2", "g1_economia", None, "Ibovespa sobe forte", "https://g1.globo.com/b", None, now, now, "[]", "[]", "infomoney:t1"))
        conn.execute("INSERT OR REPLACE INTO news_item_image(key, image_url) VALUES (?,?)", ("g1:t2", "https://s2.glbimg.com/foto.jpg"))
        conn.execute("INSERT OR REPLACE INTO bi_item(key, feed, kind, title, url, collected_at, image_url) VALUES (?,?,?,?,?,?,?)",
                     ("evil1", "w_bbc_biz", "news", "Evil", "https://example.com/e1", now, "https://127.0.0.1/a.jpg"))
        conn.execute("INSERT OR REPLACE INTO bi_item(key, feed, kind, title, url, collected_at, image_url) VALUES (?,?,?,?,?,?,?)",
                     ("evil2", "w_bbc_biz", "news", "Evil", "https://example.com/e2", now, "http://cdn.example.com/a.jpg"))
        conn.commit()
        bi_feed._touch()
        cls.KEYS = [cls.with_img, cls.without, "evil1", "evil2"]

    @classmethod
    def tearDownClass(cls):
        conn = store.db()
        conn.execute(f"DELETE FROM bi_item WHERE key IN ({','.join('?' * len(cls.KEYS))})", cls.KEYS)
        conn.execute("DELETE FROM news_item WHERE key IN ('infomoney:t1', 'g1:t2')")
        conn.execute("DELETE FROM news_item_image WHERE key IN ('infomoney:t1', 'g1:t2')")
        conn.commit()
        bi_feed._touch()
        newspages._mem.clear()

    def setUp(self):
        newspages._img_miss.clear()
        newspages._mem.clear()

    def test_column_and_coalesce(self):
        self.assertEqual(store.one("SELECT image_url FROM bi_item WHERE key=?", (self.with_img,))["image_url"],
                         "https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg")
        feed = newspages.WORLD_BY_ID["w_bbc_biz"]
        again = rf.parse(feed, _rss(BBC_ITEM.replace("</item>", f"<pubDate>{_rfc(1)}</pubDate></item>")), datetime.now(timezone.utc))
        again[0]["image"] = None  # a later poll without the picture keeps the stored one
        bi_feed.save_rows(feed, again, None)
        self.assertIsNotNone(store.one("SELECT image_url FROM bi_item WHERE key=?", (self.with_img,))["image_url"])
        bi_feed._db()  # idempotent ALTER
        cols = [r[1] for r in store.db().execute("PRAGMA table_info(bi_item)")]
        self.assertEqual(cols.count("image_url"), 1)

    def test_lookup_by_key_and_cluster(self):
        self.assertEqual(newspages.image_url_of(self.with_img), "https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg")
        self.assertIsNone(newspages.image_url_of(self.without))
        self.assertEqual(newspages.image_url_of("infomoney:t1"), "https://s2.glbimg.com/foto.jpg")  # another outlet of its story
        self.assertIsNone(newspages.image_url_of("nope"))

    def test_brazil_feed_groups_and_bi_stories_carry_the_flag(self):
        g = newsfeed.feed(hours=24, limit=4000)["groups"]
        mine = [x for x in g if x["key"] in ("infomoney:t1", "g1:t2")]
        self.assertTrue(mine and all(x["img"] for x in mine))
        story = newspages._nf_story({**mine[0], "summary": None})
        self.assertIs(story["image"], True)
        rows = newspages.bi_rows((datetime.now(timezone.utc) - timedelta(hours=24)).isoformat())
        by = {r["key"]: newspages._bi_story(r) for r in rows if r["key"] in (self.with_img, self.without)}
        self.assertIs(by[self.with_img]["image"], True)
        self.assertIs(by[self.without]["image"], False)

    def test_collapse_keeps_the_picture_of_any_member(self):
        a = {**_story("a", image=False), "title": "Same event one", "url": "u1", "others": [], "tickers": [], "topics": [], "regions": [], "alert": False,
             "summary": None, "collected_at": None}
        b = {**_story("b", publisher="FT", image=True), "title": "Same event two", "url": "u2", "others": [], "tickers": [], "topics": [], "regions": [],
             "alert": False, "summary": None, "collected_at": None}
        out = newspages.collapse([a, b], {"a": "c", "b": "c"})
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["image"])

    def test_route_is_registered(self):
        self.assertIn((r"^/api/newsimg$", newspages.h_newsimg), newspages.ROUTES_GET)

    def test_route_rejects_and_serves(self):
        with self.assertRaises(ValueError):
            newspages.h_newsimg({})
        for key in ("nope", self.without, "evil1", "evil2"):
            with self.assertRaises(LookupError) as cm:
                newspages.h_newsimg({"key": key})
            self.assertEqual(cm.exception.status, 404)
            self.assertIn("error", cm.exception.payload)
        calls = []

        def fetch(url):
            calls.append(url)
            return JPEG, "image/jpeg"

        with mock.patch.object(newspages, "_fetch_image", side_effect=fetch):
            r = newspages.h_newsimg({"key": self.with_img})
            r2 = newspages.h_newsimg({"key": self.with_img})
        self.assertIsInstance(r, Raw)
        self.assertEqual((r.body, r.content_type), (JPEG, "image/jpeg"))
        self.assertIn("max-age", r.headers["Cache-Control"])
        self.assertEqual(r2.body, JPEG)
        self.assertEqual(calls, ["https://ichef.bbci.co.uk/ace/standard/240/cpsprodpb/abc.jpg"])  # the second came from the disk cache

    def test_a_failed_fetch_is_404_and_not_retried_at_once(self):
        calls = []

        def fail(url):
            calls.append(url)
            raise net.SourceError(newspages.IMG_SOURCE, "HTTP 404", 404)

        with mock.patch.object(newspages, "_fetch_image", side_effect=fail):
            for _ in range(2):
                with self.assertRaises(LookupError) as cm:
                    newspages.h_newsimg({"key": "g1:t2"})
                self.assertEqual(cm.exception.status, 404)
        self.assertEqual(len(calls), 1)


class FetchImageTest(unittest.TestCase):
    """_fetch_image: the answer must be an image (bytes and content type) and at most IMG_MAX bytes."""

    def _resp(self, body: bytes, ctype: str, length: str | None = None):
        resp = mock.MagicMock()
        headers = {"Content-Type": ctype}
        if length is not None:
            headers["Content-Length"] = length
        resp.headers = headers
        resp.read.side_effect = lambda n=-1: body[:n] if n >= 0 else body
        return resp

    def test_types_and_size(self):
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(PNG, "image/png")), mock.patch.object(net, "record_ok"):
            self.assertEqual(newspages._fetch_image("https://img.example.com/a.png"), (PNG, "image/png"))
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(b"<html>hi</html>", "text/html")), mock.patch.object(net, "record_ok"):
            with self.assertRaises(newspages.NoImage):
                newspages._fetch_image("https://img.example.com/a.png")
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(JPEG, "text/html")), mock.patch.object(net, "record_ok"):
            with self.assertRaises(newspages.NoImage):
                newspages._fetch_image("https://img.example.com/a.png")
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(svg, "image/svg+xml")), mock.patch.object(net, "record_ok"):
            with self.assertRaises(newspages.NoImage):
                newspages._fetch_image("https://img.example.com/a.svg")
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(JPEG, "image/jpeg", str(newspages.IMG_MAX + 1))), mock.patch.object(net, "record_ok"):
            with self.assertRaises(newspages.NoImage):
                newspages._fetch_image("https://img.example.com/a.jpg")
        big = JPEG + b"\x00" * newspages.IMG_MAX
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(big, "image/jpeg")), mock.patch.object(net, "record_ok"):
            with self.assertRaises(newspages.NoImage):
                newspages._fetch_image("https://img.example.com/a.jpg")

    def test_avif(self):
        """A CDN that answers AVIF (WSJ's images.wsj.net) still gives a picture; a bare ISO box of another brand does not."""
        avif = b"\x00\x00\x00\x20ftypavif\x00\x00\x00\x00mif1miaf" + b"\x00" * 32
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(avif, "image/avif")), mock.patch.object(net, "record_ok"):
            self.assertEqual(newspages._fetch_image("https://images.example.com/im-1"), (avif, "image/avif"))
        mp4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 32
        with mock.patch.object(newspages, "_open_image", return_value=self._resp(mp4, "image/avif")), mock.patch.object(net, "record_ok"):
            with self.assertRaises(newspages.NoImage):
                newspages._fetch_image("https://images.example.com/im-2")

    def test_safe_urls(self):
        ok = ["https://ichef.bbci.co.uk/a.jpg", "https://i.guim.co.uk/img/x.jpg?w=1"]
        bad = ["http://ichef.bbci.co.uk/a.jpg", "https://127.0.0.1/a.jpg", "https://[::1]/a.jpg", "https://localhost/a.jpg", "https://router.local/a.jpg",
               "https://localhost./a.jpg", "https://router.local./a.jpg", "https://0x7f.0.0.1/a.jpg",
               "https://user:pw@cdn.example.com/a.jpg", "https://intranet/a.jpg", "file:///c:/a.jpg", "", None]
        for u in ok:
            self.assertTrue(newspages.safe_image_url(u), u)
        for u in bad:
            self.assertFalse(newspages.safe_image_url(u), u)


class BrazilFeedPicturesTest(unittest.TestCase):
    """IBGE's own pictures (the API's `imagens` path on the agency's https site), and the pictures of a Brazil-feed story
    whose leading row has an empty cluster_key (newsfeed.feed groups it under its own key)."""

    def test_ibge_image(self):
        raw = r'{"image_intro":"images\/agenciadenoticias\/releases\/PIB_release_nac_tri.jpg","float_intro":"","image_fulltext":"x.png"}'
        self.assertEqual(newsfeed.ibge_image(raw), "https://agenciadenoticias.ibge.gov.br/images/agenciadenoticias/releases/PIB_release_nac_tri.jpg")
        self.assertEqual(newsfeed.ibge_image('{"image_intro":"","image_fulltext":"images/a b.png"}'),
                         "https://agenciadenoticias.ibge.gov.br/images/a%20b.png")
        self.assertEqual(newsfeed.ibge_image({"image_intro": "http://agenciadenoticias.ibge.gov.br/images/c.jpeg"}),
                         "https://agenciadenoticias.ibge.gov.br/images/c.jpeg")
        for bad in (None, "", "not json", "[]", '{"image_intro":""}', '{"image_intro":"../../etc/a.jpg"}', '{"image_intro":"https://evil.example.com/a.jpg"}',
                    '{"image_intro":"images/a.svg"}', '{"image_intro":"images/a.jpg?x=1"}'):
            self.assertIsNone(newsfeed.ibge_image(bad), bad)
        self.assertTrue(newspages.safe_image_url(newsfeed.ibge_image(raw)))

    def test_news_ibge_rows_carry_the_picture(self):
        today = datetime.now(timezone(timedelta(hours=-3)))
        page = {"items": [{"id": 1, "tipo": "Release", "titulo": "PIB varia 0,4%", "link": "http://agenciadenoticias.ibge.gov.br/r/1.html",
                           "introducao": "O PIB variou.", "data_publicacao": today.strftime("%d/%m/%Y %H:%M:%S"),
                           "imagens": r'{"image_intro":"images\/agenciadenoticias\/releases\/PIB.jpg"}'}], "nextPage": 0, "totalPages": 1}
        with mock.patch.object(newsfeed, "get_json", return_value=page):
            rows = newsfeed.news_ibge("https://servicodados.ibge.gov.br/api/v3/noticias/", 2)
        self.assertEqual(rows[0]["image"], "https://agenciadenoticias.ibge.gov.br/images/agenciadenoticias/releases/PIB.jpg")

    def test_lead_without_cluster_key_finds_its_members_pictures(self):
        conn = newsfeed._db()
        now = datetime.now(timezone.utc).isoformat()
        older = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        rows = [("ibge:t9", "ibge", None, now), ("g1:t9", "g1_economia", "ibge:t9", now), ("valor:t9", "valor", "ibge:t9", older)]
        try:
            for key, src, cluster, at in rows:
                conn.execute("INSERT OR REPLACE INTO news_item(key, source, category, title, url, summary, published_at, collected_at, topics, tickers, cluster_key) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (key, src, None, f"PIB {key}", f"https://x.example.com/{key}", None, at, at, "[]", "[]", cluster))
            conn.execute("INSERT OR REPLACE INTO news_item_image(key, image_url) VALUES (?,?)", ("g1:t9", "https://s2-g1.glbimg.com/a.jpg"))
            conn.execute("INSERT OR REPLACE INTO news_item_image(key, image_url) VALUES (?,?)", ("valor:t9", "https://s2-valor.glbimg.com/b.jpg"))
            conn.commit()
            self.assertEqual(newspages.image_urls_of("ibge:t9"), ["https://s2-g1.glbimg.com/a.jpg", "https://s2-valor.glbimg.com/b.jpg"])
            self.assertEqual(newspages.image_urls_of("valor:t9"), ["https://s2-valor.glbimg.com/b.jpg", "https://s2-g1.glbimg.com/a.jpg"])
            conn.execute("INSERT OR REPLACE INTO news_item_image(key, image_url) VALUES (?,?)", ("ibge:t9", "https://agenciadenoticias.ibge.gov.br/images/c.jpg"))
            conn.commit()
            self.assertEqual(newspages.image_url_of("ibge:t9"), "https://agenciadenoticias.ibge.gov.br/images/c.jpg")
        finally:
            conn.execute("DELETE FROM news_item WHERE key IN ('ibge:t9', 'g1:t9', 'valor:t9')")
            conn.execute("DELETE FROM news_item_image WHERE key IN ('ibge:t9', 'g1:t9', 'valor:t9')")
            conn.commit()


class MissCacheTest(unittest.TestCase):
    """Which failures keep a picture away (an hour when the host said no, two minutes when it failed on the way) and which
    never do (this worker's own limits: the circuit breaker, the download cap); the next picture of the story is tried."""

    def setUp(self):
        newspages._img_miss.clear()
        self.url = f"https://pics.example.com/{time.time_ns()}.jpg"
        p = mock.patch.object(newspages, "image_urls_of", side_effect=lambda key: [self.url])
        p.start()
        self.addCleanup(p.stop)

    def _fails(self, err):
        with mock.patch.object(newspages, "_fetch_image", side_effect=err):
            with self.assertRaises(LookupError) as cm:
                newspages.story_image("k")
        self.assertEqual(cm.exception.status, 404)

    def test_an_open_breaker_is_not_a_missing_picture(self):
        net._breakers[newspages.IMG_SOURCE] = {"open_until": net._monotonic() + 60, "probing": False}
        try:
            with mock.patch("socket.create_connection", side_effect=AssertionError("no connection while the breaker is open")):
                with self.assertRaises(LookupError):
                    newspages.story_image("k")
        finally:
            net._breakers.pop(newspages.IMG_SOURCE, None)
            net.STATS.pop(newspages.IMG_SOURCE, None)
        self.assertNotIn(self.url, newspages._img_miss)
        with mock.patch.object(newspages, "_fetch_image", return_value=(JPEG, "image/jpeg")):
            self.assertEqual(newspages.story_image("k"), (JPEG, "image/jpeg"))

    def test_the_download_cap_is_not_a_missing_picture(self):
        err = net.SourceError(newspages.IMG_SOURCE, "too many downloads")
        err.saturated = True
        self._fails(err)
        self.assertNotIn(self.url, newspages._img_miss)

    def test_host_answers_and_network_errors(self):
        self._fails(net.SourceError(newspages.IMG_SOURCE, "HTTP 503", 503))
        self.assertLessEqual(newspages._img_miss[self.url] - time.time(), newspages.IMG_RETRY_TTL)
        newspages._img_miss.clear()
        self._fails(net.SourceError(newspages.IMG_SOURCE, "HTTP 429", 429))
        self.assertLessEqual(newspages._img_miss[self.url] - time.time(), newspages.IMG_RETRY_TTL)
        newspages._img_miss.clear()
        err = net.SourceError(newspages.IMG_SOURCE, "network error: timed out")
        err.reached = True
        self._fails(err)
        self.assertLessEqual(newspages._img_miss[self.url] - time.time(), newspages.IMG_RETRY_TTL)
        newspages._img_miss.clear()
        self._fails(net.SourceError(newspages.IMG_SOURCE, "HTTP 403", 403))
        self.assertGreater(newspages._img_miss[self.url] - time.time(), newspages.IMG_RETRY_TTL)
        newspages._img_miss.clear()
        self._fails(newspages.NoImage("too large"))
        self.assertGreater(newspages._img_miss[self.url] - time.time(), newspages.IMG_RETRY_TTL)

    def test_the_next_picture_of_the_story(self):
        other = self.url.replace(".jpg", "-b.jpg")

        def fetch(url):
            if url == self.url:
                raise newspages.NoImage("imagem grande demais / image too large")
            return PNG, "image/png"

        with mock.patch.object(newspages, "image_urls_of", side_effect=lambda key: [self.url, other]), \
                mock.patch.object(newspages, "_fetch_image", side_effect=fetch):
            self.assertEqual(newspages.story_image("k"), (PNG, "image/png"))
        self.assertIn(self.url, newspages._img_miss)

    def test_a_body_cut_after_the_headers_is_a_short_miss(self):
        for exc in (TimeoutError("timed out"), ConnectionResetError(), http.client.IncompleteRead(b"\xff\xd8")):
            newspages._img_miss.clear()
            resp = mock.MagicMock()
            resp.headers = {"Content-Type": "image/jpeg"}
            resp.read.side_effect = exc
            with mock.patch.object(newspages, "_open_image", return_value=resp), mock.patch.object(net, "record_ok") as rec:
                with self.assertRaises(newspages.NoImage) as cm:
                    newspages._fetch_image(self.url)
                self.assertEqual(cm.exception.miss, newspages.IMG_RETRY_TTL)
                self.assertIs(rec.call_args.args[1], False)
                resp.close.assert_called()
                with self.assertRaises(LookupError):
                    newspages.story_image("k")
            self.assertIn(self.url, newspages._img_miss)


class _Hits(http.server.BaseHTTPRequestHandler):
    hits: list = []

    def do_GET(self):  # noqa: N802
        _Hits.hits.append(self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


class ImageSsrfTest(unittest.TestCase):
    """The picture fetch never reaches this machine or the LAN: redirects are re-checked (https, named public host),
    plain http is refused, and the name must resolve to (and the socket connect to) a public address."""

    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), _Hits)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.port = cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        _Hits.hits.clear()
        self.opener = newspages._image_opener()
        self.redirect = next(h for h in self.opener.handlers if isinstance(h, urllib.request.HTTPRedirectHandler))

    def _headers(self, location):
        m = email.message.Message()
        m["Location"] = location
        return m

    def test_redirect_to_the_worker_or_plain_http_is_refused(self):
        for target in (f"http://127.0.0.1:{self.port}/api/x?refresh=1", f"https://127.0.0.1:{self.port}/api/x", "https://localhost./a.jpg",
                       "http://cdn.example.com/a.jpg", "https://router.lan/a.jpg"):
            fp = mock.MagicMock()
            req = urllib.request.Request("https://pics.example.com/a.jpg")
            with self.assertRaises(newspages.NoImage, msg=target):
                self.redirect.http_error_302(req, fp, 302, "Found", self._headers(target))
            fp.close.assert_called()
        self.assertEqual(_Hits.hits, [])

    def test_redirect_to_another_public_https_name_is_followed(self):
        req = urllib.request.Request("https://pics.example.com/a.jpg")
        new = self.redirect.redirect_request(req, mock.MagicMock(), 302, "Found", self._headers("https://cdn2.example.com/b.jpg"),
                                             "https://cdn2.example.com/b.jpg")
        self.assertEqual(new.full_url, "https://cdn2.example.com/b.jpg")
        self.assertEqual(self.redirect.max_redirections, 4)

    def test_plain_http_is_never_opened(self):
        with self.assertRaises(newspages.NoImage):
            self.opener.open(f"http://127.0.0.1:{self.port}/api/x", timeout=5)
        self.assertEqual(_Hits.hits, [])

    def test_a_name_resolving_to_a_private_address_is_refused(self):
        for addr in ("127.0.0.1", "10.0.0.5", "169.254.169.254"):
            with mock.patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 443))]), \
                    mock.patch("socket.create_connection", side_effect=AssertionError("must not connect")):
                with self.assertRaises(newspages.NoImage, msg=addr):
                    newspages._open_image("https://pics.example.com/a.jpg")

    def test_the_connected_peer_is_checked(self):
        sock = mock.MagicMock()
        sock.getpeername.return_value = ("192.168.1.1", 443)
        with mock.patch("socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]), \
                mock.patch("socket.create_connection", return_value=sock):
            with self.assertRaises(newspages.NoImage):
                newspages._open_image("https://pics.example.com/a.jpg")
        sock.close.assert_called()
        self.assertFalse(sock.sendall.called)

    def test_public_address(self):
        for ip in ("127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                   "::1", "::ffff:127.0.0.1", "fe80::1%eth0", "fc00::1", "", "not-an-ip"):
            self.assertFalse(newspages.public_address(ip), ip)
        for ip in ("93.184.216.34", "8.8.8.8", "2606:4700::1111"):
            self.assertTrue(newspages.public_address(ip), ip)


class SpotlightTest(unittest.TestCase):
    def test_picks_ranked_recent_stories_with_a_picture(self):
        now = time.time()
        items = [_story("old", hours=30, score=20), _story("noimg", image=False, score=19), _story("sport", group="sport", score=18),
                 _story("rel", group="release", score=17), _story("a1", score=10), _story("a2", score=9), _story("b1", publisher="FT", score=8),
                 _story("c1", publisher="BBC", group="trade", score=8.5), _story("d1", publisher="WSJ", score=1), _story("e1", publisher="NYT", score=0.5),
                 _story("f1", publisher="DW", score=0.1)]
        got = [s["key"] for s in newspages.spotlight(items, now)]
        self.assertEqual(len(got), 5)
        self.assertNotIn("old", got)
        self.assertNotIn("noimg", got)
        self.assertNotIn("sport", got)
        self.assertNotIn("rel", got)
        self.assertEqual(got[:2], ["a1", "b1"])  # press is preferred; one per publisher before a second one
        self.assertNotIn("a2", got)  # five other publishers fill the five places first
        self.assertEqual(newspages.spotlight([], now), [])

    def test_top_has_spotlight_and_flags(self):
        conn = bi_feed._db()
        feed = newspages.WORLD_BY_ID["w_bbc_biz"]
        rows = rf.parse(feed, _rss(BBC_ITEM.replace("</item>", f"<pubDate>{_rfc(1)}</pubDate></item>"),
                                   NO_IMAGE_ITEM.replace("</item>", f"<pubDate>{_rfc(2)}</pubDate></item>")), datetime.now(timezone.utc))
        bi_feed.save_rows(feed, rows, None)
        newspages._mem.clear()
        try:
            with mock.patch.object(newsfeed, "feed", return_value={"groups": []}), mock.patch.object(newspages, "ensure"):
                d = newspages.h_top({"edition": "ALL", "hours": "72"})
            self.assertTrue(d["spotlight"])
            self.assertTrue(all(s["image"] for s in d["spotlight"]))
            keys = {s["key"] for s in d["stories"] if s["image"]}
            self.assertIn(rows[0]["key"] if rows[0]["image"] else rows[1]["key"], keys)
            self.assertNotIn("image_url", d["spotlight"][0])  # the URL itself never leaves the worker
        finally:
            conn.execute(f"DELETE FROM bi_item WHERE key IN ({','.join('?' * len(rows))})", [r["key"] for r in rows])
            conn.commit()
            bi_feed._touch()
            newspages._mem.clear()


class CodesTest(unittest.TestCase):
    def test_each_src_code_names_one_publisher(self):
        by = defaultdict(set)
        for f in rf.FEEDS + newspages.WORLD_FEEDS:
            by[f["code"]].add(f["publisher"])
        self.assertEqual({c: p for c, p in by.items() if len(p) > 1}, {})
        same = {"BCB": {"Banco Central do Brasil"}}  # the Brazil feed's "BCB" is the same institution
        for s in newsfeed.SOURCES:
            code = newspages.NF_CODE.get(s[1], s[1][:4].upper())
            if code in by and s[1] not in by[code]:
                self.assertEqual(by[code], same.get(code), f"{code}: {s[1]} and {by[code]}")
        self.assertTrue(all(2 <= len(c) <= 4 for c in by), [c for c in by if not 2 <= len(c) <= 4])
        self.assertEqual(rf.FEED_BY_ID["bankingdive"]["code"], "BKD")


if __name__ == "__main__":
    unittest.main()
