"""ALTD WP4 sources, offline: Tranco, Google Trends, App Store RSS / iTunes lookup / Google Play, All the Places and
Wikipedia pageviews. Parsers are fed small inline samples in each provider's documented shape (numbers invented);
the public functions run with net patched, so no test can reach the network (net._send fails the test)."""

from _isolation import TMP as _TMP  # noqa: F401  (must stay the first import: pins temp state/data dirs)

import calendar  # noqa: E402
import email.message  # noqa: E402
import json  # noqa: E402
import unittest  # noqa: E402
import urllib.parse  # noqa: E402
from datetime import date, datetime, timedelta, timezone  # noqa: E402
from unittest import mock  # noqa: E402

from personalbb_worker import config, net, store  # noqa: E402
from personalbb_worker.net import SourceError  # noqa: E402
from personalbb_worker.sources import alltheplaces, appstores, gtrends, tranco, wikiviews  # noqa: E402

PREFIXES = ("tranco:", "gtrends:", "appstores:", "alltheplaces:", "wikiviews:")


def _no_network(*a, **k):
    raise AssertionError("network call in an offline test")


class _Offline(unittest.TestCase):
    """net._send fails the test; the kv caches of these sources start empty; live mode."""

    def setUp(self):
        p = mock.patch.object(net, "_send", side_effect=_no_network)
        self.send = p.start()
        self.addCleanup(p.stop)
        m = mock.patch.object(config, "MODE", "live")
        m.start()
        self.addCleanup(m.stop)
        conn = store.db()
        for pre in PREFIXES:
            conn.execute("DELETE FROM kv WHERE k LIKE ?", (pre + "%",))
        conn.commit()

    def fixtures_mode(self):
        m = mock.patch.object(config, "MODE", "fixtures")
        m.start()
        self.addCleanup(m.stop)


# ------------------------------------------------------------------ Tranco

class TrancoTest(_Offline):
    PAYLOAD = {"ranks": [{"date": "2026-12-02", "rank": 1490}, {"date": "2026-12-01", "rank": 1500},
                         {"date": "bad", "rank": 3}, {"date": "2026-11-30", "rank": 0}, "junk"]}

    def test_normalize_domain(self):
        self.assertEqual(tranco.normalize_domain("https://www.Wingstop.com/menu?x=1"), "wingstop.com")
        self.assertEqual(tranco.normalize_domain("WINGSTOP.COM."), "wingstop.com")
        self.assertEqual(tranco.normalize_domain("shop.example.co.uk:443"), "shop.example.co.uk")
        for bad in ("", "localhost", "not a domain", "http://"):
            with self.assertRaises(ValueError):
                tranco.normalize_domain(bad)

    def test_parse_ranks(self):
        self.assertEqual(tranco.parse_ranks(self.PAYLOAD), [["2026-12-01", 1500], ["2026-12-02", 1490]])
        self.assertEqual(tranco.parse_ranks({"ranks": []}), [])
        with self.assertRaises(SourceError):
            tranco.parse_ranks({"error": "x"})

    def test_ranks_through_net(self):
        with mock.patch.object(net, "get_json", return_value=self.PAYLOAD) as gj:
            out = tranco.ranks("www.wingstop.com", force=True)
        self.assertTrue(gj.call_args.args[0].endswith("/api/ranks/domain/wingstop.com"))
        self.assertEqual(gj.call_args.args[1], tranco.SOURCE)
        self.assertEqual((out["domain"], out["in_list"], out["stale"], out["fixture"]), ("wingstop.com", True, False, False))
        self.assertEqual(out["points"][-1], ["2026-12-02", 1490])
        with mock.patch.object(net, "get_json", side_effect=SourceError(tranco.SOURCE, "HTTP 429", 429)):
            again = tranco.ranks("wingstop.com", force=True)
        self.assertTrue(again["stale"])
        self.assertEqual(again["points"], out["points"])
        with mock.patch.object(net, "get_json", return_value={"ranks": []}):
            self.assertFalse(tranco.ranks("unranked-example.com")["in_list"])

    def test_fixtures(self):
        self.fixtures_mode()
        a, b = tranco.ranks("wingstop.com"), tranco.ranks("wingstop.com")
        self.assertTrue(a["fixture"])
        self.assertEqual(a["points"], b["points"])
        self.assertEqual(len(a["points"]), 430)
        self.assertEqual(a["points"][-1][0], (date.today() - timedelta(days=1)).isoformat())

    def test_check(self):
        y = (date.today() - timedelta(days=1)).isoformat()
        self.assertIn("#50", tranco.check({"domain": "netflix.com", "points": [[y, 50]]}))
        for bad in ({"points": []}, {"points": [[y, 500]]}, {"points": [["2020-01-01", 5]]}):
            with self.assertRaises(AssertionError):
                tranco.check(bad)


# ------------------------------------------------------------------ Google Trends

def _epoch(d: str) -> int:
    return calendar.timegm(date.fromisoformat(d).timetuple())


EXPLORE = ")]}'\n" + json.dumps({"widgets": [
    {"id": "GEO_MAP", "token": "G", "request": {}},
    {"id": "TIMESERIES", "token": "APP6_TOKEN", "request": {"time": "2020-12-03 2025-12-03", "resolution": "WEEK",
                                                            "comparisonItem": []}}]})
MULTILINE = ")]}',\n" + json.dumps({"default": {"timelineData": [
    {"time": str(_epoch("2025-11-16")), "value": [50, 0], "hasData": [True, False]},
    {"time": str(_epoch("2025-11-23")), "value": [60, 40], "hasData": [True, True]},
    {"time": str(_epoch("2025-11-30")), "value": [70, 45], "hasData": [True, True], "isPartial": True}]}})


class _Resp:
    """What urllib's urlopen returns, as far as gtrends._read_with_cookies reads it."""

    def __init__(self, body: bytes, cookies=()):
        self.body = body
        self.headers = email.message.Message()
        for c in cookies:
            self.headers["Set-Cookie"] = c

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


class GoogleTrendsTest(_Offline):
    def setUp(self):
        super().setUp()
        saved = dict(gtrends._gate)
        self.addCleanup(lambda: (gtrends._gate.clear(), gtrends._gate.update(saved)))
        stats = dict(net.STATS[gtrends.SOURCE]) if gtrends.SOURCE in net.STATS else None
        self.addCleanup(lambda: net.STATS.pop(gtrends.SOURCE, None) if stats is None
                        else net.STATS.__setitem__(gtrends.SOURCE, stats))
        gtrends._gate.update(cookie=None, cookie_at=0.0, backoff_until=0.0, consecutive_429=0, blocked_day=None,
                             day=None, calls=0)
        self.t = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc).timestamp()
        p = mock.patch.object(gtrends, "_now", lambda: self.t)
        p.start()
        self.addCleanup(p.stop)

    def test_inputs(self):
        self.assertEqual(gtrends.norm_terms(["Wingstop", "wingstop ", "Chipotle"]), ["wingstop", "chipotle"])
        self.assertEqual(gtrends.norm_terms("wingstop,chipotle", anchor="Costco"), ["wingstop", "chipotle", "costco"])
        self.assertEqual(gtrends.norm_terms(["/m/0abc12", "x"]), ["/m/0abc12", "x"])
        for bad in ([], ["a", "b", "c", "d", "e", "f"], [""]):
            with self.assertRaises(ValueError):
                gtrends.norm_terms(bad)
        self.assertEqual(gtrends.norm_geo("us"), "US")
        self.assertEqual(gtrends.norm_geo("WW"), "")
        self.assertEqual(gtrends.norm_geo("US-CA"), "US-CA")
        with self.assertRaises(ValueError):
            gtrends.norm_geo("USA")
        self.assertEqual(gtrends.norm_timeframe("Today 5-y"), "today 5-y")
        self.assertEqual(gtrends.norm_timeframe("2024-01-01 2024-12-31"), "2024-01-01 2024-12-31")
        with self.assertRaises(ValueError):
            gtrends.norm_timeframe("now 1-H")

    def test_parse_explore(self):
        w = gtrends.parse_explore(EXPLORE.encode())
        self.assertEqual(w["token"], "APP6_TOKEN")
        self.assertEqual(w["request"]["resolution"], "WEEK")
        with self.assertRaises(SourceError):
            gtrends.parse_explore(")]}'\n" + json.dumps({"widgets": [{"id": "GEO_MAP"}]}))
        with self.assertRaises(SourceError):
            gtrends.parse_explore(b"<html>sorry</html>")

    def test_parse_multiline_weekly(self):
        out = gtrends.parse_multiline(MULTILINE.encode(), ["wingstop", "chipotle"], "WEEK")
        self.assertEqual(out["freq"], "W")
        self.assertEqual(out["points"]["wingstop"], [["2025-11-22", 50.0], ["2025-11-29", 60.0]])
        self.assertEqual(out["points"]["chipotle"], [["2025-11-22", None], ["2025-11-29", 40.0]])
        self.assertEqual(out["partial"], "2025-12-06")

    def test_parse_multiline_daily_monthly(self):
        raw = ")]}'," + json.dumps({"default": {"timelineData": [{"time": str(_epoch("2025-02-01")), "value": [7]}]}})
        self.assertEqual(gtrends.parse_multiline(raw, ["x"], "MONTH")["points"]["x"], [["2025-02-28", 7.0]])
        self.assertEqual(gtrends.parse_multiline(raw, ["x"], "DAY")["points"]["x"], [["2025-02-01", 7.0]])
        with self.assertRaises(SourceError):
            gtrends.parse_multiline(raw, ["x"], "HOUR")
        with self.assertRaises(SourceError):
            gtrends.parse_multiline(")]}',{}", ["x"], "WEEK")

    def _fake_send(self, req, source, timeout, retry, consume):
        self.assertEqual(source, gtrends.SOURCE)
        self.assertFalse(retry, "net must not retry Google Trends calls")
        url = req.full_url
        self.urls.append((url, req.get_header("Cookie")))
        self.referers.append(req.get_header("Referer"))
        if url.startswith(gtrends.API + "/explore?"):
            return consume(_Resp(EXPLORE.encode(), ["SEARCH_SAMESITE=s1; path=/; SameSite=strict"]))
        if url.startswith(gtrends.API + "/widgetdata/multiline?"):
            return consume(_Resp(MULTILINE.encode()))
        if url.startswith(gtrends.HOME + "?geo="):
            return consume(_Resp(b"<html></html>", ["NID=abc123; expires=Fri, 01 Jan 2027 00:00:00 GMT; path=/",
                                                    "AEC=xyz; path=/"]))
        raise AssertionError(url)

    def test_interest_flow(self):
        self.urls, self.referers = [], []
        self.send.side_effect = self._fake_send
        out = gtrends.interest(["Wingstop", "Chipotle"], "US", "today 5-y", force=True)
        self.assertEqual(len(self.urls), 3)
        self.assertEqual(self.referers, [None, out["url"], out["url"]])  # the API calls name the explore page
        self.assertIsNone(self.urls[0][1])  # the session page goes without a cookie
        self.assertEqual(self.urls[1][1], "NID=abc123; AEC=xyz")
        req = json.loads(urllib.parse.parse_qs(urllib.parse.urlsplit(self.urls[1][0]).query)["req"][0])
        self.assertEqual([c["keyword"] for c in req["comparisonItem"]], ["wingstop", "chipotle"])
        self.assertEqual({c["geo"] for c in req["comparisonItem"]}, {"US"})
        self.assertIn("token=APP6_TOKEN", self.urls[2][0])
        self.assertEqual(self.urls[2][1], "NID=abc123; AEC=xyz; SEARCH_SAMESITE=s1")  # explore's cookie goes along
        self.assertEqual((out["freq"], out["anchor"], out["terms"], out["fixture"], out["stale"]),
                         ("W", "wingstop", ["wingstop", "chipotle"], False, False))
        self.assertEqual(out["points"]["chipotle"][-1], ["2025-11-29", 40.0])
        self.assertTrue(out["url"].startswith("https://trends.google.com/trends/explore?"))
        # a 429 on the refresh: the cached copy is served, flagged stale, and the gate backs off
        self.send.side_effect = SourceError(gtrends.SOURCE, "HTTP 429", 429)
        gtrends._gate["cookie"] = None
        again = gtrends.interest(["wingstop", "chipotle"], "US", "today 5-y", force=True)
        self.assertTrue(again["stale"])
        self.assertEqual(again["points"], out["points"])
        self.assertEqual(gtrends.gate()["consecutive_429"], 1)

    def test_session_classified_as_robot(self):
        """explore marks the widget USER_TYPE_SCRAPER: no data call, no call until the next UTC day, stale copy kept."""
        robot = json.loads(EXPLORE[5:])
        robot["widgets"][1]["request"]["userConfig"] = {"userType": "USER_TYPE_SCRAPER"}
        self.assertTrue(gtrends.flagged_as_robot(gtrends.parse_explore(")]}'\n" + json.dumps(robot))))
        self.assertFalse(gtrends.flagged_as_robot(gtrends.parse_explore(EXPLORE)))
        self.assertFalse(gtrends.flagged_as_robot({"request": {"userConfig": {"userType": "USER_TYPE_LEGIT_USER"}}}))
        self.urls, self.referers = [], []
        self.send.side_effect = self._fake_send
        first = gtrends.interest(["wingstop"], "US", "today 12-m")
        real = self._fake_send

        def robot_send(req, source, timeout, retry, consume):
            if req.full_url.startswith(gtrends.API + "/explore?"):
                self.urls.append((req.full_url, None))
                return consume(_Resp((")]}'\n" + json.dumps(robot)).encode()))
            return real(req, source, timeout, retry, consume)
        self.send.side_effect = robot_send
        gtrends._gate["cookie"] = None
        self.urls = []
        again = gtrends.interest(["wingstop"], "US", "today 12-m", force=True)
        self.assertTrue(again["stale"])
        self.assertEqual(again["points"], first["points"])
        self.assertFalse(any("/widgetdata/" in u for u, _ in self.urls), "no data call for a robot-marked session")
        self.assertEqual(gtrends.gate()["blocked_day"], "2026-12-03")
        self.assertIn("USER_TYPE_SCRAPER", net.STATS[gtrends.SOURCE]["last_error"])
        n = self.send.call_count
        with self.assertRaises(SourceError):
            gtrends._call("https://trends.google.com/trends/api/explore?x", "NID=a")
        self.assertEqual(self.send.call_count, n)

    def test_merge_cookies(self):
        self.assertEqual(gtrends.merge_cookies(None, ["NID=1; path=/; HttpOnly", "AEC=2; Secure", "junk"]), "NID=1; AEC=2")
        self.assertEqual(gtrends.merge_cookies("NID=1; AEC=2", ["NID=3; path=/"]), "NID=3; AEC=2")
        self.assertIsNone(gtrends.merge_cookies(None, []))

    def test_no_session_cookie(self):
        self.send.side_effect = lambda req, s, t, r, consume: consume(_Resp(b"", ["CONSENT=x; path=/"]))
        with self.assertRaises(SourceError):
            gtrends._cookie("US")

    def test_429_backoff_then_daily_block(self):
        self.send.side_effect = SourceError(gtrends.SOURCE, "HTTP 429", 429)
        with self.assertRaises(SourceError) as cm:
            gtrends._call("https://trends.google.com/trends/api/explore?x", "NID=a")
        self.assertEqual((cm.exception.status, cm.exception.retry_after), (429, gtrends.BACKOFF))
        self.assertEqual(self.send.call_count, 1)
        with self.assertRaises(SourceError):  # inside the back-off: no request at all
            gtrends._call("https://trends.google.com/trends/api/explore?x", "NID=a")
        self.assertEqual(self.send.call_count, 1)
        self.t += gtrends.BACKOFF + 1
        with self.assertRaises(SourceError):  # second 429 in a row: no more calls today
            gtrends._call("https://trends.google.com/trends/api/explore?x", "NID=a")
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(gtrends.gate()["blocked_day"], "2026-12-03")
        self.t += 3 * 3600
        with self.assertRaises(SourceError):
            gtrends._call("https://trends.google.com/trends/api/explore?x", "NID=a")
        self.assertEqual(self.send.call_count, 2)
        self.t = datetime(2026, 12, 4, 0, 5, tzinfo=timezone.utc).timestamp()  # next UTC day
        self.send.side_effect = lambda req, s, t, r, consume: consume(_Resp(b"ok"))
        self.assertEqual(gtrends._call("https://trends.google.com/trends/api/explore?x", "NID=a"), (b"ok", []))
        self.assertEqual(gtrends.gate()["consecutive_429"], 0)
        self.assertNotIn("NID", json.dumps(gtrends.gate()))  # the gate never shows the cookie value

    def test_daily_budget(self):
        gtrends._gate.update(day="2026-12-03", calls=gtrends.MAX_CALLS_DAY)
        with self.assertRaises(SourceError) as cm:
            gtrends._call("https://trends.google.com/trends/api/explore?x", None)
        self.assertEqual(cm.exception.status, 429)
        self.send.assert_not_called()

    def test_fixtures(self):
        self.fixtures_mode()
        a = gtrends.interest(["wingstop", "chipotle"], "US", "today 5-y")
        b = gtrends.interest(["wingstop", "chipotle"], "US", "today 5-y")
        self.assertTrue(a["fixture"])
        self.assertEqual(a["points"], b["points"])
        self.assertEqual((a["freq"], len(a["points"]["wingstop"])), ("W", 261))
        self.assertEqual(max(v for row in a["points"].values() for _, v in row), 100)
        self.assertEqual(gtrends.interest(["x"], "BR", "today 3-m")["freq"], "D")
        self.assertIn("261 pontos", gtrends.check(a, 50))
        with self.assertRaises(AssertionError):
            gtrends.check({"terms": ["x"], "points": {"x": [["2025-01-04", None]]}})


# ------------------------------------------------------------------ App stores

CHART = {"feed": {"entry": [
    {"im:name": {"label": "Wingstop"},
     "id": {"label": "https://apps.apple.com/us/app/wingstop/id454719277?uo=2",
            "attributes": {"im:id": "454719277", "im:bundleId": "com.wingstop.ios"}},
     "im:artist": {"label": "Wingstop Restaurants Inc.",
                   "attributes": {"href": "https://apps.apple.com/us/developer/wingstop/id454719280?uo=2"}},
     "category": {"attributes": {"im:id": "6023", "term": "Food & Drink", "label": "Food & Drink"}}},
    {"im:name": {"label": "Second"}, "id": {"attributes": {"im:id": "331177714"}},
     "category": {"attributes": {"im:id": "6023", "label": "Food & Drink"}}}]}}
LOOKUP = {"resultCount": 2, "results": [
    {"wrapperType": "software", "trackId": 331177714, "trackName": "Starbucks", "bundleId": "com.starbucks.mystarbucks",
     "userRatingCount": 5123456, "averageUserRating": 4.78, "version": "6.80", "primaryGenreId": 6023,
     "currentVersionReleaseDate": "2026-11-20T10:00:00Z", "primaryGenreName": "Food & Drink", "artistId": 331177717,
     "artistName": "Starbucks Coffee Company"},
    {"wrapperType": "artist", "artistId": 1}]}


def _play_html(real=48887536, ratings=1601373, score=4.8263803) -> str:
    app = [None] * 146
    app[0] = ["Starbucks"]
    app[13] = ["10,000,000+", 10000000, real]
    app[51] = [[None, score], [None, [None, 100], [None, 200], [None, 300], [None, 400], [None, 500]],
               [None, ratings], [None, 52000]]
    app[68] = ["Starbucks Coffee Company"]
    app[79] = [[["Food & Drink"]]]
    app[140] = [[["6.80.1"]]]
    app[145] = [[None, [1764547200]]]
    data = json.dumps([None, [None, None, app]], separators=(",", ":"))
    return ("<html><script nonce=\"n\">AF_initDataCallback({key: 'ds:5', hash: '7', data:" + data
            + ", sideChannel: {}});</script></html>")


class AppStoresTest(_Offline):
    def test_inputs(self):
        self.assertEqual(appstores.norm_ids("id454719277, 331177714,454719277"), ["454719277", "331177714"])
        self.assertEqual(appstores.norm_package(" com.starbucks.mobilecard "), "com.starbucks.mobilecard")
        self.assertEqual(appstores.norm_cc("US"), "us")
        self.assertIsNone(appstores.norm_genre(None))
        self.assertEqual(appstores.norm_genre(6023), "6023")
        for fn, bad in ((appstores.norm_ids, "abc"), (appstores.norm_ids, []), (appstores.norm_package, "starbucks"),
                        (appstores.norm_cc, "usa"), (appstores.norm_genre, "food")):
            with self.assertRaises(ValueError):
                fn(bad)

    def test_parse_chart(self):
        rows = appstores.parse_chart(CHART)
        self.assertEqual([r["rank"] for r in rows], [1, 2])
        self.assertEqual((rows[0]["id"], rows[0]["artist_id"], rows[0]["genre_id"], rows[0]["bundle_id"]),
                         ("454719277", "454719280", "6023", "com.wingstop.ios"))
        self.assertEqual(len(appstores.parse_chart({"feed": {"entry": CHART["feed"]["entry"][0]}})), 1)
        self.assertEqual(appstores.parse_chart({"feed": {"author": {}}}), [])
        with self.assertRaises(SourceError):
            appstores.parse_chart({"status": 404})

    def test_parse_lookup(self):
        out = appstores.parse_lookup(LOOKUP)
        self.assertEqual(list(out), ["331177714"])
        a = out["331177714"]
        self.assertEqual((a["ratings"], a["rating"], a["version"], a["genre_id"], a["version_date"]),
                         (5123456, 4.78, "6.80", "6023", "2026-11-20"))
        with self.assertRaises(SourceError):
            appstores.parse_lookup({"errorMessage": "x"})

    def test_parse_play(self):
        out = appstores.parse_play(_play_html())
        self.assertEqual((out["title"], out["real_installs"], out["min_installs"], out["ratings"], out["reviews"]),
                         ("Starbucks", 48887536, 10000000, 1601373, 52000))
        self.assertAlmostEqual(out["score"], 4.8263803)
        self.assertEqual(out["histogram"], [100, 200, 300, 400, 500])
        self.assertEqual((out["version"], out["updated"], out["developer"], out["genre"]),
                         ("6.80.1", "2025-12-01", "Starbucks Coffee Company", "Food & Drink"))
        with self.assertRaises(SourceError):
            appstores.parse_play("<html>no data</html>")
        with self.assertRaises(SourceError):
            appstores.parse_play(_play_html(real=None, ratings=None))

    def test_chart_snapshot(self):
        with mock.patch.object(net, "get_json", return_value=CHART) as gj:
            snap = appstores.chart_snapshot("US", "topfree", 6023, force=True)
            rows = appstores.ios_chart("us", "topfree", "6023")  # cached: no second request
        self.assertEqual(gj.call_count, 1)
        self.assertEqual(gj.call_args.args[0], "https://itunes.apple.com/us/rss/topfreeapplications/limit=100/genre=6023/json")
        self.assertEqual((snap["cc"], snap["chart"], snap["genre"], snap["stale"], len(snap["rows"])),
                         ("us", "topfree", "6023", False, 2))
        self.assertEqual(rows, snap["rows"])
        with mock.patch.object(net, "get_json", return_value={"feed": {}}):
            with self.assertRaises(SourceError):  # an empty feed is missing data, never an empty chart
                appstores.chart_snapshot("gb", "topgrossing", force=True)
        with self.assertRaises(ValueError):
            appstores.chart_snapshot("us", "toppaid")

    def test_ios_lookup(self):
        def fake(url, source, timeout=30, headers=None):
            self.assertEqual(source, appstores.LOOKUP_SOURCE)
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            self.assertEqual((q["country"], q["entity"], q["d"]), (["us"], ["software"], [date.today().strftime("%Y%m%d")]))
            ids = q["id"][0].split(",")
            calls.append(len(ids))
            return {"results": [{"trackId": int(i), "userRatingCount": 10, "averageUserRating": 4.0}
                                for i in ids if i != "999999"]}
        calls: list = []
        with mock.patch.object(net, "get_json", side_effect=fake):
            out = appstores.ios_lookup(["331177714", "999999"], "us", force=True)
            self.assertEqual((list(out["apps"]), out["missing"], out["stale"]), (["331177714"], ["999999"], False))
            many = appstores.ios_lookup([str(100000 + i) for i in range(201)], "us", force=True)
        self.assertEqual(calls, [2, 200, 1])
        self.assertEqual(len(many["apps"]), 201)

    def test_play_details(self):
        with mock.patch.object(net, "get_bytes", return_value=_play_html().encode()) as gb:
            out = appstores.play_details("com.starbucks.mobilecard", "US", force=True)
        url, source = gb.call_args.args[:2]
        self.assertEqual((url, source), ("https://play.google.com/store/apps/details?id=com.starbucks.mobilecard&hl=en&gl=us",
                                         appstores.PLAY_SOURCE))
        self.assertNotIn("User-Agent", gb.call_args.kwargs["headers"])  # net's own app UA, never a browser string
        self.assertEqual((out["package"], out["gl"], out["real_installs"], out["fixture"]),
                         ("com.starbucks.mobilecard", "us", 48887536, False))
        with mock.patch.object(net, "get_bytes", side_effect=SourceError(appstores.PLAY_SOURCE, "HTTP 404", 404)):
            with self.assertRaises(LookupError):
                appstores.play_details("com.example.gone", force=True)

    def test_fixtures(self):
        self.fixtures_mode()
        a, b = appstores.ios_chart("us", "topfree"), appstores.ios_chart("us", "topfree")
        self.assertEqual(a, b)
        self.assertEqual([r["rank"] for r in a], list(range(1, 101)))
        lk = appstores.ios_lookup(["331177714"], "us")
        self.assertTrue(lk["fixture"])
        self.assertIsInstance(lk["apps"]["331177714"]["ratings"], int)
        pl = appstores.play_details("com.starbucks.mobilecard")
        self.assertTrue(pl["fixture"])
        self.assertEqual(appstores.play_details("com.starbucks.mobilecard")["real_installs"], pl["real_installs"])

    def test_canary_validators(self):
        rows = [{"rank": i, "id": str(i), "name": f"a{i}"} for i in range(1, 101)]
        self.assertIn("100 apps", appstores.check_chart(rows))
        self.assertIn("avaliações", appstores.check_lookup({"apps": {"1": {"name": "x", "ratings": 5}}}, "1"))
        self.assertIn("instalações", appstores.check_play({"title": "x", "real_installs": 10}))
        for fn, arg in ((appstores.check_chart, rows[:10]), (appstores.check_lookup, {"apps": {}}),
                        (appstores.check_play, {"real_installs": None})):
            with self.assertRaises(AssertionError):
                fn(arg)


# ------------------------------------------------------------------ All the Places

RUN = "2026-11-29-13-32-15"
LATEST = {"run_id": RUN, "start_time": "2026-11-29T13:32:15Z", "end_time": "2026-12-02T20:01:00Z",
          "stats_url": f"https://alltheplaces-data.openaddresses.io/runs/{RUN}/stats/_results.json", "spiders": 4321,
          "total_lines": 3000000}
STATS = {"item_scraped_count": 2736, "atp/country/US": 2001, "atp/country/ca": 50, "atp/country/XYZ": 3,
         "log_count/ERROR": 2, "finish_reason": "finished", "finish_time": "2026-12-01T10:00:00",
         "start_time": "2026-12-01T09:40:00"}


class AllThePlacesTest(_Offline):
    def test_inputs(self):
        self.assertEqual(alltheplaces.norm_run(RUN), RUN)
        self.assertEqual(alltheplaces.norm_spider(" Wingstop "), "wingstop")
        for fn, bad in ((alltheplaces.norm_run, "2026-11-29"), (alltheplaces.norm_spider, "wing stop"),
                        (alltheplaces.norm_spider, "../x")):
            with self.assertRaises(ValueError):
                fn(bad)

    def test_parse_runs(self):
        run = alltheplaces.parse_latest(LATEST)
        self.assertEqual((run["run_id"], run["spiders"], run["stats_url"][:8]), (RUN, 4321, "https://"))
        hist = alltheplaces.parse_history([LATEST, {"run_id": "2021-11-13-13-32-00", "stats_url": "ftp://x"},
                                           {"run_id": "bad"}, "junk"])
        self.assertEqual([r["run_id"] for r in hist], ["2021-11-13-13-32-00", RUN])
        self.assertIsNone(hist[0]["stats_url"])
        for fn, bad in ((alltheplaces.parse_latest, {"x": 1}), (alltheplaces.parse_history, {"runs": []})):
            with self.assertRaises(SourceError):
                fn(bad)

    def test_parse_results_and_stats(self):
        res = alltheplaces.parse_results({"count": 3, "results": [{"spider": "wingstop", "features": 2736, "errors": 0},
                                                                  {"spider": "broken", "features": None, "errors": 4},
                                                                  "junk"]})
        self.assertEqual(res, {"wingstop": {"features": 2736, "errors": 0}, "broken": {"features": None, "errors": 4}})
        st = alltheplaces.parse_spider_stats(STATS)
        self.assertEqual((st["count"], st["countries"], st["errors"], st["finish_reason"]),
                         (2736, {"US": 2001, "CA": 50}, 2, "finished"))
        empty = alltheplaces.parse_spider_stats({"finish_reason": "finished", "start_time": "x"})
        self.assertEqual((empty["count"], empty["errors"]), (0, 0))
        for fn, bad in ((alltheplaces.parse_results, {"count": 0}), (alltheplaces.parse_spider_stats, {"x": 1})):
            with self.assertRaises(SourceError):
                fn(bad)

    def test_requests(self):
        with mock.patch.object(net, "get_json", return_value=LATEST) as gj:
            run = alltheplaces.latest_run(force=True)
        self.assertEqual(gj.call_args.args[0], "https://data.alltheplaces.xyz/runs/latest.json")
        self.assertEqual(gj.call_args.kwargs["headers"]["Accept-Encoding"], "identity")
        self.assertEqual((run["run_id"], run["stale"], run["fixture"]), (RUN, False, False))
        with mock.patch.object(net, "get_bytes", return_value=json.dumps(STATS).encode()) as gb:
            st = alltheplaces.spider_stats(RUN, "wingstop")
        self.assertEqual(gb.call_args.args[0], f"https://alltheplaces-data.openaddresses.io/runs/{RUN}/stats/wingstop.json")
        self.assertEqual(gb.call_args.kwargs["headers"]["Accept-Encoding"], "identity")
        self.assertEqual(st["countries"]["US"], 2001)
        body = json.dumps({"count": 1, "results": [{"spider": "wingstop", "features": 9, "errors": 0}]}).encode()
        with mock.patch.object(net, "get_bytes", return_value=body) as gb:
            self.assertEqual(alltheplaces.run_results(RUN)["spiders"], {"wingstop": {"features": 9, "errors": 0}})
        self.assertEqual(gb.call_args.args[0], LATEST["stats_url"])
        # a missing object (S3: 403), an empty 200 (old runs) or a complete non-JSON answer: no data for that run
        for answer in (SourceError(alltheplaces.SOURCE, "HTTP 403", 403), b"", b"  \n", b"<Error>x</Error>"):
            kw = {"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}
            with mock.patch.object(net, "get_bytes", **kw):
                with self.assertRaises(LookupError):
                    alltheplaces.spider_stats(RUN, "nosuchspider")
                with self.assertRaises(LookupError):
                    alltheplaces.run_results(RUN)
        with mock.patch.object(net, "get_bytes", side_effect=SourceError(alltheplaces.SOURCE, "HTTP 503", 503)):
            with self.assertRaises(SourceError):  # a provider failure stays a failure (asked again later)
                alltheplaces.run_results(RUN)
        with self.assertRaises(LookupError):  # before the per-spider files: no request at all
            alltheplaces.spider_stats("2025-03-15-13-32-00", "wingstop")
        self.send.assert_not_called()

    def test_fixtures(self):
        self.fixtures_mode()
        runs = alltheplaces.runs()
        self.assertEqual(len(runs), 260)
        self.assertEqual(runs, sorted(runs, key=lambda r: r["run_id"]))
        self.assertTrue(alltheplaces.latest_run()["fixture"])
        st = alltheplaces.spider_stats(runs[-1]["run_id"], "wingstop")
        self.assertEqual(st["countries"]["US"], st["count"])
        self.assertIn("wingstop", alltheplaces.run_results(runs[-1]["run_id"])["spiders"])

    def test_check(self):
        recent = {**LATEST, "run_id": (date.today() - timedelta(days=3)).isoformat() + "-13-32-15"}
        self.assertIn("4321 spiders", alltheplaces.check(recent))
        for bad in ({**recent, "spiders": 12}, {**recent, "run_id": "2020-01-01-00-00-00"}, {}):
            with self.assertRaises(AssertionError):
                alltheplaces.check(bad)


# ------------------------------------------------------------------ Wikipedia pageviews

class WikiViewsTest(_Offline):
    def test_inputs(self):
        self.assertEqual(wikiviews.norm_project("EN.wikipedia"), "en.wikipedia")
        self.assertEqual(wikiviews.norm_article(" Wingstop Inc "), "Wingstop_Inc")
        for fn, bad in ((wikiviews.norm_project, "wikipedia"), (wikiviews.norm_project, "en.wiktionary"),
                        (wikiviews.norm_article, ""), (wikiviews.norm_article, "a|b")):
            with self.assertRaises(ValueError):
                fn(bad)
        with self.assertRaises(ValueError):
            wikiviews.daily("Wingstop", start="2026-02-01", end="2026-01-01")
        with self.assertRaises(ValueError):
            wikiviews.daily("Wingstop", start="01/02/2026")

    def test_parse(self):
        payload = {"items": [{"timestamp": "2026110100", "views": 120}, {"timestamp": "2026103100", "views": 100},
                             {"timestamp": "bad", "views": 1}, {"timestamp": "2026110200", "views": True}]}
        self.assertEqual(wikiviews.parse(payload), [["2026-10-31", 100], ["2026-11-01", 120]])
        with self.assertRaises(SourceError):
            wikiviews.parse({"type": "not_found"})

    def test_to_monthly_keeps_complete_months(self):
        rows = [["2026-10-30", 10], ["2026-10-31", 20]] + [[f"2026-11-{d:02d}", 5] for d in range(1, 31)]
        self.assertEqual(wikiviews.to_monthly(rows), [["2026-10-31", 30], ["2026-11-30", 150]])
        self.assertEqual(wikiviews.to_monthly(rows[:-1]), [["2026-10-31", 30]])  # November not over in the data yet
        self.assertEqual(wikiviews.to_monthly([]), [])

    def test_monthly_and_daily_through_one_request(self):
        rows = [["2026-10-30", 10], ["2026-10-31", 20]] + [[f"2026-11-{d:02d}", 5] for d in range(1, 31)] + \
               [["2026-12-01", 7]]
        items = [{"project": "en.wikipedia", "timestamp": d.replace("-", "") + "00", "views": v} for d, v in rows]
        with mock.patch.object(net, "get_json", return_value={"items": items}) as gj:
            out = wikiviews.monthly("Wingstop", force=True)
            days = wikiviews.daily("Wingstop", start="2026-11-30", end="2026-12-01")  # cached: same request
        self.assertEqual(gj.call_count, 1)
        hi = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
        self.assertTrue(gj.call_args.args[0].endswith(f"/en.wikipedia/all-access/user/Wingstop/daily/2015070100/{hi}00"))
        self.assertEqual(out["points"], [["2026-10-31", 30], ["2026-11-30", 150]])
        self.assertEqual(days["points"], [["2026-11-30", 5], ["2026-12-01", 7]])
        self.assertEqual((out["freq"], out["kind"], out["fixture"], out["url"], days["freq"]),
                         ("M", "flow", False, "https://en.wikipedia.org/wiki/Wingstop", "D"))

    def test_daily_missing_article(self):
        with mock.patch.object(net, "get_json", side_effect=SourceError(wikiviews.SOURCE, "HTTP 404", 404)):
            with self.assertRaises(LookupError):
                wikiviews.daily("No_such_article_xyz", force=True)

    def test_fixtures(self):
        self.fixtures_mode()
        d = wikiviews.daily("Wingstop")
        self.assertTrue(d["fixture"])
        self.assertEqual(d["points"], wikiviews.daily("Wingstop")["points"])
        m = wikiviews.monthly("Wingstop")
        self.assertEqual((m["freq"], m["fixture"]), ("M", True))
        self.assertLessEqual(m["points"][-1][0], (date.today() - timedelta(days=1)).isoformat())
        self.assertEqual(m["points"][-1][0][8:], f"{wikiviews._month_end(date.fromisoformat(m['points'][-1][0])).day:02d}")


if __name__ == "__main__":
    unittest.main()
