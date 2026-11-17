"""KRNS AI (krns.py): PortWatch aggregation and summaries, the hawkish/dovish lexicon, impact mapping, feed parsing,
topic news, the image proxy guard, trend tiles and the assembled payloads — all offline, sources stubbed."""

import _isolation  # noqa: F401  (throwaway state dir before importing the worker)

import json
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import apidoc, app, krns as K
from personalbb_worker.net import SourceError

NOW = datetime(2026, 11, 6, 12, tzinfo=timezone.utc)
passthrough = mock.patch.object(K, "cached", side_effect=lambda key, ttl, fetch: (fetch(), "2026-11-06T12:00:00+00:00", False))


def days(n, start="2026-07-01"):
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]


def pw_row(d, c=10, t=5, b=7, g=2, r=1, imp=1000.0, exp=500.0, **extra):
    return {"date": d, "portcalls_container": c, "portcalls_tanker": t, "portcalls_dry_bulk": b,
            "portcalls_general_cargo": g, "portcalls_roro": r, "import": imp, "export": exp, **extra}


# ------------------------------------------------------------------ PortWatch helpers

class PortWatchHelpers(unittest.TestCase):
    def test_daily_rows_sums_ports_per_date_and_keeps_missing_as_none(self):
        rows = K.daily_rows([pw_row("2026-10-02", c=3, portid="a"), pw_row("2026-10-01", c=4, portid="a"),
                             pw_row("2026-10-01", c=6, g=None, r=None, portid="b"), {"date": "bad", "portcalls_container": 9}])
        self.assertEqual([r["date"] for r in rows], ["2026-10-01", "2026-10-02"])
        first = rows[0]
        self.assertEqual(first["containers"], 10)
        self.assertEqual(first["others"], 3)          # port b has no general cargo / ro-ro: only a's 2 + 1
        self.assertEqual(first["ports"], 2)
        self.assertEqual(first["imports"], 2000.0)
        none = K.daily_rows([{"date": "2026-10-01", "portcalls_container": None}])[0]
        self.assertIsNone(none["containers"])          # missing stays missing, never 0
        self.assertIsNone(none["others"])

    def test_moving_average_needs_five_observations(self):
        out = K.moving_avg([1, 2, 3, 4, None, 6, 7, 8], 7, 5)
        self.assertEqual(out[:4], [None, None, None, None])
        self.assertIsNone(out[4])                      # 4 values in the window so far
        self.assertEqual(out[5], round((1 + 2 + 3 + 4 + 6) / 5, 2))
        self.assertEqual(out[7], round((2 + 3 + 4 + 6 + 7 + 8) / 6, 2))

    def test_summary_last_week_vs_prior_four(self):
        vals = [100.0] * 28 + [110.0] * 7
        s = K.summary(vals)
        self.assertEqual(s["last7"], 110.0)
        self.assertEqual(s["base28"], 100.0)
        self.assertEqual(s["chg_pct"], 10.0)
        self.assertEqual(s["trend"], "up")
        self.assertEqual(K.summary([100.0] * 28 + [99.0] * 7)["trend"], "flat")
        short = K.summary([5.0] * 10)
        self.assertIsNone(short["base28"])
        self.assertIsNone(short["chg_pct"])
        self.assertIsNone(short["trend"])
        self.assertIsNone(K.summary([None] * 40)["last7"])

    def test_month_filter_crosses_the_year(self):
        w = K.month_filter("2025-11-20", today=date(2026, 2, 3))
        self.assertEqual(w, "((year=2025 AND month IN (11,12)) OR (year=2026 AND month IN (1,2)))")

    def test_compact_ports_drops_rows_without_coordinates(self):
        rows = K.compact_ports([
            {"portid": "p1", "portname": "A", "ISO3": "CHN", "lat": 31.2, "lon": 121.6, "vessel_count_total": 10,
             "vessel_count_container": 4, "vessel_count_tanker": 3, "vessel_count_dry_bulk": 2, "vessel_count_general_cargo": 1,
             "vessel_count_RoRo": None},
            {"portid": "p2", "portname": "B", "ISO3": "USA", "lat": None, "lon": -118},
            {"portid": "p3", "portname": "C", "ISO3": "USA", "lat": 95, "lon": 0},
        ])
        self.assertEqual(rows, [["p1", "A", "CHN", 31.2, 121.6, 10.0, 4.0, 3.0, 2.0, 1.0]])

    def test_route_lines_reads_line_and_multiline(self):
        gj = {"features": [{"geometry": {"type": "LineString", "coordinates": [[1.234, 2.345], [3, 4]]}},
                           {"geometry": {"type": "MultiLineString", "coordinates": [[[5, 6], [7, 8], [9, 10]], [[11, 12]]]}},
                           {"geometry": {"type": "Point", "coordinates": [1, 2]}}]}
        self.assertEqual(K.route_lines(gj), [[[1.23, 2.35], [3, 4]], [[5, 6], [7, 8], [9, 10]]])


class Logistics(unittest.TestCase):
    def test_country_group_payload(self):
        ds = days(120)
        calls = []

        def rows(service, params, layer=0, max_pages=6):
            calls.append((service, params["where"]))
            if service == "Monthly_TradeNow":
                return [{"date": "2026-09-01", "trade_value": 122.0, "trade_volume": 107.0},
                        {"date": "2025-09-01", "trade_value": 100.0, "trade_volume": 100.0}]
            return [pw_row(d, c=200 + (i >= 113) * 20) for i, d in enumerate(ds)]

        with passthrough, mock.patch.object(K, "_pw_rows", side_effect=rows):
            d = K.h_logistics({"group": "chn", "days": "120"})
        self.assertEqual(d["group"], "CHN")
        self.assertEqual(len(d["dates"]), 120)
        self.assertEqual(d["summary"]["containers"]["last7"], 220.0)
        self.assertEqual(d["summary"]["containers"]["trend"], "up")
        self.assertEqual(d["summary"]["others"]["last7"], 3.0)
        self.assertEqual(d["trade"]["value_yoy"], 22.0)
        self.assertEqual(d["latest"], ds[-1])
        self.assertEqual(calls[0][0], "Daily_Trade_Data_REG")
        self.assertIn("ISO3='CHN'", calls[0][1])

    def test_port_group_queries_each_port_and_sums(self):
        ds = days(60, (date.today() - timedelta(days=60)).isoformat())
        seen = []

        def rows(service, params, layer=0, max_pages=6):
            if service == "Monthly_TradeNow":
                raise SourceError(K.PW_SOURCE, "HTTP 504")
            seen.append(params["where"])
            return [pw_row(d, c=1, t=1, b=1, g=0, r=0) for d in ds]

        with passthrough, mock.patch.object(K, "_pw_rows", side_effect=rows):
            d = K.h_logistics({"group": "USWC", "days": "45"})
        self.assertEqual(len(seen), 4)                 # one query per West Coast port
        self.assertTrue(all("year=" in w and "portid='" in w for w in seen))
        self.assertEqual(d["daily"]["containers"][-1], 4.0)
        self.assertEqual(len(d["dates"]), 45)
        self.assertIn("HTTP 504", d["errors"][0])     # the nowcast failing does not sink the payload
        self.assertNotIn("trade", d)
        self.assertTrue(d["note"])

    def test_port_day_missing_for_one_port_is_blank_not_a_partial_sum(self):
        ds = days(40, (date.today() - timedelta(days=40)).isoformat())  # inside the query window (_since)

        def rows(service, params, layer=0, max_pages=6):
            if service == "Monthly_TradeNow":
                return []
            la = "port664" in params["where"]
            # LA-Long Beach lacks day 10 and the newest day; the other ports have every day
            return [pw_row(d, c=10 if la else 1) for i, d in enumerate(ds) if not (la and i in (10, 39))]

        with passthrough, mock.patch.object(K, "_pw_rows", side_effect=rows):
            d = K.h_logistics({"group": "USWC", "days": "35"})
        self.assertEqual(d["latest"], ds[38])          # the newest, incomplete day is dropped
        i10 = d["dates"].index(ds[10])
        self.assertIsNone(d["daily"]["containers"][i10])
        self.assertEqual(d["daily"]["containers"][i10 + 1], 13.0)

    def test_bad_group_and_days(self):
        with self.assertRaises(ValueError):
            K.h_logistics({"group": "XXX"})
        with self.assertRaises(ValueError):
            K.h_logistics({"group": "CHN", "days": "5"})

    def test_empty_source_is_an_error_not_zeros(self):
        with passthrough, mock.patch.object(K, "_pw_rows", return_value=[]):
            with self.assertRaises(SourceError):
                K.h_logistics({"group": "CHN"})


# ------------------------------------------------------------------ listener (NLP)

class Lexicon(unittest.TestCase):
    def test_hawkish_statement(self):
        s = K.score_text("Inflation remains elevated. The Committee decided to raise the target range for the federal funds rate. "
                         "Upside risks to inflation have increased.")
        self.assertEqual(s["stance"], "hawkish")
        self.assertGreater(s["net"], 0.5)
        self.assertEqual(s["evidence"][0]["dir"], "hawk")
        self.assertIn("inflation", s["topics"])

    def test_dovish_statement(self):
        s = K.score_text("Inflation has eased substantially. The labor market has softened and downside risks to employment rose. "
                         "The Committee decided to lower the target range for the federal funds rate.")
        self.assertEqual(s["stance"], "dovish")
        self.assertLess(s["net"], -0.5)

    def test_negation_flips_the_cue(self):
        s = K.score_text("It is not appropriate to cut rates at this time.")
        self.assertGreater(s["hawk"], 0)
        self.assertEqual(s["dove"], 0)
        self.assertEqual(s["stance"], "hawkish")

    def test_portuguese_copom(self):
        s = K.score_text("O Comitê decidiu elevar a taxa Selic. O cenário exige política monetária significativamente contracionista "
                         "e os riscos de alta para a inflação seguem elevados.")
        self.assertEqual(s["stance"], "hawkish")
        d = K.score_text("O Comitê decidiu pela redução da taxa Selic e vê espaço para cortes adicionais.")
        self.assertEqual(d["stance"], "dovish")

    def test_no_cue_means_no_stance(self):
        s = K.score_text("Supervisory modernization after the bank failure: lessons for examiners.")
        self.assertIsNone(s["stance"])
        self.assertEqual(s["net"], 0.0)
        self.assertEqual(s["evidence"], [])

    def test_real_decision_wording(self):
        ecb = K.score_text("The Governing Council today decided to lower the three key ECB interest rates by 25 basis points. "
                           "The Governing Council is determined to ensure that inflation stabilises at its 2% target.")
        self.assertEqual(ecb["stance"], "dovish")
        self.assertEqual(K.score_text("The Committee will not hesitate to lower interest rates if needed.")["stance"], "dovish")
        self.assertEqual(K.score_text("Because inflation is no longer elevated, we cut rates.")["stance"], "dovish")
        une = K.score_text("The unemployment rate increased to 4.4 percent.")
        self.assertEqual(une["hawk"], 0)
        self.assertEqual(une["stance"], "dovish")
        self.assertEqual(K.score_text("Inflation is not high.")["hawk"], 0)
        self.assertEqual(K.score_text("O Comitê decidiu reduzir a taxa básica de juros em 0,25 ponto.")["stance"], "dovish")
        self.assertEqual(K.score_text("Copom eleva a taxa básica de juros para 15%.")["stance"], "hawkish")

    def test_history_counts_less_than_intent(self):
        told = K.score_text("In 2022 inflation was too high and we were raising rates.")
        said = K.score_text("Inflation is too high and we are raising rates.")
        self.assertLess(told["hawk"], said["hawk"])
        self.assertEqual(K.score_text("Inflation was too high.", past_damp=False)["hawk"], K.score_text("Inflation is too high.")["hawk"])

    def test_decision_adds_to_the_text(self):
        s = K.score_text("Sem sinais no texto.", decision=1)
        self.assertEqual(s["stance"], "hawkish")
        self.assertEqual(s["hawk"], 3.0)
        cut = K.score_text("Os riscos de alta para a inflação seguem elevados. Há desancoragem das expectativas.", decision=-1)
        self.assertNotEqual(cut["stance"], "hawkish")   # a cut with hawkish guidance is not read as a hawkish act

    def test_impact_mapping_and_decay(self):
        hot = K.impact("FED", 0.9, 1.0, "statement", 0.5)
        self.assertEqual(hot["level"], "high")
        self.assertEqual({a["asset"]: a["dir"] for a in hot["assets"]}["S&P 500"], "down")
        dove = K.impact("BCB", -0.9, 1.0, "statement", 0.5)
        self.assertEqual({a["asset"]: a["dir"] for a in dove["assets"]}["DI1"], "down")
        old = K.impact("FED", 0.9, 1.0, "statement", 30)
        self.assertEqual(old["level"], "low")
        self.assertEqual(K.impact("ECB", 0.1, 1.0, "speech", 0)["assets"], [])

    def test_bank_tone_weights_recent_policy_texts(self):
        items = [
            {"bank": "FED", "kind": "statement", "net": 0.8, "confidence": 1.0, "stance": "hawkish", "published_at": "2026-11-05T18:00:00Z"},
            {"bank": "FED", "kind": "speech", "net": -0.5, "confidence": 0.5, "stance": "dovish", "published_at": "2026-11-04T18:00:00Z"},
            {"bank": "FED", "kind": "statement", "net": -1.0, "confidence": 1.0, "stance": "dovish", "published_at": "2026-08-01T18:00:00Z"},
            {"bank": "FED", "kind": "speech", "net": 0.0, "confidence": 0.0, "stance": None, "published_at": "2026-11-05T18:00:00Z"},
        ]
        tone = K.bank_tone(items, "FED", NOW)
        self.assertEqual(tone["n"], 2)                 # the August text is outside 45 days; no-signal items do not count
        self.assertEqual(tone["stance"], "hawkish")
        self.assertEqual(K.bank_tone(items, "ECB", NOW), {"score": None, "stance": None, "n": 0, "last": None})


FED_RSS = """<rss><channel><title>FRB</title>
<item><title>Federal Reserve issues FOMC statement</title><link><![CDATA[https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm]]></link>
<description><![CDATA[Federal Reserve issues FOMC statement]]></description><pubDate><![CDATA[Wed, 28 Oct 2026 18:00:00 GMT]]></pubDate></item>
<item><title>Waller, The Signaling Value of Projections</title><link><![CDATA[https://www.federalreserve.gov/newsevents/speech/waller20261020a.htm]]></link>
<description><![CDATA[Speech At a conference]]></description><pubDate><![CDATA[Tue, 20 Oct 2026 14:00:00 GMT]]></pubDate></item>
<item><title>Minutes of the Board's discount rate meetings</title><link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20261020b.htm</link>
<pubDate>Tue, 20 Oct 2026 18:00:00 GMT</pubDate></item>
</channel></rss>"""
ECB_RSS = """<rss><channel><item><title> Isabel Schnabel: Navigating stormy waters</title><link>https://www.ecb.europa.eu//press/key/date/2026/html/ecb.sp261105_1.en.html</link>
<pubDate>Thu, 05 Nov 2026 09:00:00 +0100</pubDate></item>
<item><title>Monetary policy decisions</title><link>https://www.ecb.europa.eu/press/pr/date/2026/html/ecb.mp261029~x.en.html</link><pubDate>Thu, 29 Oct 2026 14:15:00 +0100</pubDate></item>
</channel></rss>"""


class Feeds(unittest.TestCase):
    def test_parse_rss_and_classify(self):
        items = K.parse_rss(FED_RSS)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["published_at"], "2026-10-28T18:00:00Z")
        self.assertEqual(K.classify("fed_policy", items[0]["title"], items[0]["link"]), ("statement", "FOMC"))
        self.assertEqual(K.classify("fed_speech", items[1]["title"], items[1]["link"]), ("speech", "Waller"))
        self.assertEqual(K.classify("fed_policy", items[2]["title"], items[2]["link"])[0], "other")
        self.assertEqual(K.classify("fed_policy", "Minutes of the Federal Open Market Committee, September 15-16, 2026", "x")[0], "minutes")
        ecb = K.parse_rss(ECB_RSS)
        self.assertTrue(ecb[0]["link"].startswith("https://www.ecb.europa.eu/press/key/"))   # the feed's double slash fixed
        self.assertEqual(K.classify("ecb", ecb[0]["title"], ecb[0]["link"]), ("speech", "Isabel Schnabel"))
        self.assertEqual(K.classify("ecb", ecb[1]["title"], ecb[1]["link"])[0], "statement")
        self.assertEqual(K.classify("ecb", "Account of the monetary policy meeting", "https://www.ecb.europa.eu/press/accounts/2026/x")[0], "minutes")

    def test_article_text_keeps_the_article_only(self):
        fed = ('<div id="nav">Menu: inflation remains elevated</div><div id="article"><h3>Federal Reserve issues FOMC statement</h3>'
               '<!-- tracking --><p>The Committee decided to lower the target range.</p><p>Share</p></div><div id="lastUpdate">Last update</div>')
        text = K.article_text(fed, "www.federalreserve.gov")
        self.assertIn("decided to lower the target range", text)
        self.assertNotIn("Menu", text)
        self.assertNotIn("Last update", text)
        self.assertNotIn("Share", text)
        ecb = "<header>nav</header><main><p>Rates are restrictive.</p></main><footer>foot</footer>"
        self.assertEqual(K.article_text(ecb, "www.ecb.europa.eu"), "Rates are restrictive.")

    def test_doc_text_only_fetches_central_bank_hosts(self):
        with mock.patch.object(K, "get_bytes") as gb:
            self.assertIsNone(K.doc_text("https://example.com/speech.htm", "x"))
        gb.assert_not_called()

    def test_build_listener(self):
        def get_text(url, source):
            if "ecb" in url:
                raise SourceError("ECB", "HTTP 503")
            return FED_RSS if "press_monetary" in url else "<rss></rss>"

        texts = {"monetary20261028a": "Inflation remains elevated. The Committee decided to raise the target range."}
        with passthrough, mock.patch.object(K, "_age_days", side_effect=lambda iso, now: 1.0), \
                mock.patch.object(K.newsfeed, "get_text", side_effect=get_text), \
                mock.patch.object(K, "doc_text", side_effect=lambda url, src: next((v for k, v in texts.items() if k in url), None)), \
                mock.patch.object(K.bcb_site, "statements", return_value=[
                    {"meeting": 282, "date": "2026-11-04", "title": "Copom mantém a Selic", "selic": 13.75},
                    {"meeting": 281, "date": "2026-09-16", "title": "Copom reduz a Selic", "selic": 13.75 + 0.25}]), \
                mock.patch.object(K.cbank, "_minutes", return_value=[{"meeting": 281, "date": "2026-09-16", "published": "2026-09-22", "title": "Ata 281"}]), \
                mock.patch.object(K.cbank, "h_copom_doc", return_value={"blocks": [{"text": "Os riscos de alta para a inflação seguem elevados.", "h": False}]}):
            d = K.h_listener({})
        self.assertTrue(any("HTTP 503" in e for e in d["errors"]))
        ata = next(x for x in d["items"] if x["key"] == "copom-ata-281")   # the minutes of the meeting that has them
        self.assertEqual((ata["kind"], ata["published_at"], ata["basis"]), ("minutes", "2026-09-22T11:00:00Z", "text"))
        self.assertFalse(any(x["key"] == "copom-ata-282" for x in d["items"]))  # not published yet: not invented
        self.assertEqual(K.copom_key("copom-ata-281"), ("ata", 281))
        self.assertEqual(K.copom_key("copom-282"), ("comunicado", 282))
        fomc = next(x for x in d["items"] if x["kind"] == "statement" and x["bank"] == "FED")
        self.assertEqual(fomc["stance"], "hawkish")
        self.assertEqual(fomc["basis"], "text")
        self.assertTrue(fomc["impact"]["assets"])
        other = next(x for x in d["items"] if x["kind"] == "other")
        self.assertEqual(other["basis"], "summary")    # discount-rate minutes: never fetched
        copom = [x for x in d["items"] if x["bank"] == "BCB" and x["kind"] == "statement"]
        self.assertEqual(copom[0]["decision"]["chg_bp"], -25)   # 14.00 → 13.75: read as a dovish decision
        self.assertIsNone(copom[1]["decision"]["chg_bp"])        # no earlier statement: blank, not 0
        self.assertGreaterEqual(copom[0]["dove"], 3.0)          # the cut itself counts on the dovish side
        self.assertNotIn("_decision", copom[0])
        self.assertEqual(d["banks"]["FED"]["stance"], "hawkish")
        self.assertNotIn("_text", copom[0])
        self.assertNotIn("_fetch", fomc)


class ListenerOutage(unittest.TestCase):
    def test_every_source_failing_raises_so_the_cache_keeps_the_last_good_copy(self):
        with passthrough, mock.patch.object(K.newsfeed, "get_text", side_effect=SourceError("x", "offline")), \
                mock.patch.object(K.bcb_site, "statements", side_effect=SourceError("BCB", "offline")):
            with self.assertRaises(SourceError):
                K.build_listener()


class ListenerAI(unittest.TestCase):
    payload = {"items": [{"key": "abc", "bank": "FED", "kind": "statement", "title": "FOMC statement", "url": "https://www.federalreserve.gov/x",
                          "source": "Federal Reserve", "description": None, "published_at": "2026-10-28T18:00:00Z"}], "banks": {}, "errors": []}

    def setUp(self):
        _isolation.ai_consent()  # AF-5.0: scripted model calls need the user's consent (the gate stays on)

    def test_without_key_is_disabled(self):
        with passthrough, mock.patch.object(K, "build_listener", return_value=self.payload), \
                mock.patch.object(K.ai, "_key", side_effect=ValueError("sem chave ANTHROPIC_API_KEY")):
            self.assertEqual(K.h_listener_ai({"key": "abc"}), {"disabled": "sem chave ANTHROPIC_API_KEY"})

    def test_unknown_item(self):
        with passthrough, mock.patch.object(K, "build_listener", return_value=self.payload):
            with self.assertRaises(LookupError):
                K.h_listener_ai({"key": "zzz"})

    def test_reading_is_cached(self):
        reply = {"stance": "hawkish", "score": 9, "intent": "keep rates high", "summary": "s",
                 "impacts": [{"asset": "UST 2Y", "direction": "up", "why": "w"}]}
        msg = {"content": [{"type": "text", "text": json.dumps(reply)}], "_cost": 0.002, "stop_reason": "end_turn"}
        with passthrough, mock.patch.object(K, "build_listener", return_value=self.payload), \
                mock.patch.object(K.ai, "_key", return_value="k"), mock.patch.object(K.ai, "call", return_value=msg) as call, \
                mock.patch.object(K, "doc_text", return_value="Inflation remains elevated."):
            first = K.h_listener_ai({"key": "abc", "lang": "en"})
            second = K.h_listener_ai({"key": "abc", "lang": "en"})
        self.assertEqual(first["score"], 5)            # clamped to −5…+5
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(call.call_count, 1)
        body = call.call_args[0][1]
        self.assertEqual(body["output_config"]["format"]["type"], "json_schema")

    def test_summary_only_reading_is_not_kept(self):
        reply = {"stance": "neutral", "score": 0, "intent": "i", "summary": "s", "impacts": []}
        msg = {"content": [{"type": "text", "text": json.dumps(reply)}], "_cost": 0.001, "stop_reason": "end_turn"}
        payload = {**self.payload, "items": [{**self.payload["items"][0], "key": "sum1"}]}
        with passthrough, mock.patch.object(K, "build_listener", return_value=payload), \
                mock.patch.object(K.ai, "_key", return_value="k"), mock.patch.object(K.ai, "call", return_value=msg) as call, \
                mock.patch.object(K, "doc_text", side_effect=SourceError("Federal Reserve", "HTTP 503")):
            self.assertEqual(K.h_listener_ai({"key": "sum1"})["basis"], "summary")
            K.h_listener_ai({"key": "sum1"})
        self.assertEqual(call.call_count, 2)           # not cached: the next click tries the full text again


# ------------------------------------------------------------------ news + image proxy

BING = """<rss><channel><item><title>US Tariffs on Mexico Stay</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;aid=&amp;url=https%3a%2f%2fwww.example.com%2fusmca-story&amp;c=1</link>
<description>Tariffs stay.</description><pubDate>Thu, 05 Nov 2026 13:39:00 GMT</pubDate><News:Source>The Rio Times</News:Source>
<News:Image>http://www.bing.com/th?id=ONUT.2hYt-bnl&amp;pid=News</News:Image></item>
<item><title>US Tariffs on Mexico Stay</title><link>https://dup.example.com/x</link><pubDate>Thu, 05 Nov 2026 10:00:00 GMT</pubDate></item>
<item><title>Old story</title><link>https://old.example.com/x</link><pubDate>Mon, 08 Dec 2025 07:03:00 GMT</pubDate>
<News:Image>https://evil.example.com/pixel.gif</News:Image></item></channel></rss>"""
GNEWS = """<rss><channel><item><title>USMCA review nears - Reuters</title><link>https://news.google.com/rss/articles/abc</link>
<pubDate>Wed, 04 Nov 2026 20:48:42 GMT</pubDate><source url="https://www.reuters.com">Reuters</source></item></channel></rss>"""


class News(unittest.TestCase):
    def test_parse_bing(self):
        rows = K.parse_bing(BING)
        self.assertEqual(rows[0]["url"], "https://www.example.com/usmca-story")
        self.assertEqual(rows[0]["source"], "The Rio Times")
        self.assertTrue(rows[0]["image"].startswith("/api/krns/img?u=http%3A%2F%2Fwww.bing.com%2Fth"))
        self.assertIsNone(rows[2]["image"])            # thumbnails from any other host are dropped

    def test_parse_gnews_strips_the_publisher(self):
        rows = K.parse_gnews(GNEWS)
        self.assertEqual(rows[0]["title"], "USMCA review nears")
        self.assertEqual(rows[0]["source"], "Reuters")

    def test_clean_news(self):
        rows = K.clean_news(K.parse_bing(BING), NOW)
        self.assertEqual(len(rows), 1)                 # duplicate title and the 2025 story dropped
        self.assertEqual(len(rows[0]["id"]), 16)

    def test_h_news_falls_back_to_google(self):
        def gb(url, source, timeout=30, headers=None):
            if "bing.com" in url:
                raise SourceError("Bing News", "HTTP 429")
            return GNEWS.encode()

        with passthrough, mock.patch.object(K, "get_bytes", side_effect=gb):
            d = K.h_news({"topic": "USMCA"})
        self.assertEqual(d["via"], "Google News")
        self.assertEqual(d["topic"], "USMCA")
        self.assertIn("HTTP 429", d["errors"][0])

    def test_h_news_errors(self):
        with self.assertRaises(ValueError):
            K.h_news({"topic": "NOPE"})
        with self.assertRaises(ValueError):
            K.h_news({})
        with passthrough, mock.patch.object(K, "get_bytes", side_effect=SourceError("x", "down")):
            with self.assertRaises(SourceError):
                K.h_news({"q": "anything"})

    def test_image_proxy_guard(self):
        for bad in ("https://evil.example.com/a.jpg", "http://www.bing.com/th?id=x&u=http://evil", "file:///etc/passwd",
                    "http://127.0.0.1:18100/api/ledger", "http://www.bing.com/th?id=abc\n", "http://www.bing.com.evil.io/th?id=a"):
            with self.assertRaises(ValueError, msg=bad):
                K.h_img({"u": bad})
        jpeg = b"\xff\xd8\xff\xe0" + b"0" * 100
        with mock.patch.object(K, "get_bytes", return_value=jpeg) as gb:
            r = K.h_img({"u": "http://www.bing.com/th?id=ONUT.abc&pid=News"})
            K.h_img({"u": "http://www.bing.com/th?id=ONUT.abc&pid=News"})
        self.assertEqual(r.content_type, "image/jpeg")
        self.assertEqual(gb.call_count, 1)             # served from memory the second time
        self.assertTrue(gb.call_args[0][0].startswith("https://www.bing.com/th?id=ONUT.abc"))
        with mock.patch.object(K, "get_bytes", return_value=b"<html>not an image</html>"):
            with self.assertRaises(ValueError):
                K.h_img({"u": "http://www.bing.com/th?id=ONUT.other"})

    def test_image_type(self):
        self.assertEqual(K.image_type(b"\x89PNG\r\n\x1a\nxxxx"), "image/png")
        self.assertEqual(K.image_type(b"RIFF1234WEBPxxxx"), "image/webp")
        self.assertIsNone(K.image_type(b"GIF00"))


# ------------------------------------------------------------------ trends

class Trends(unittest.TestCase):
    def test_monthly_tile_modes(self):
        rows = [(f"2025-{m:02d}-01", 100.0 + m) for m in range(1, 13)] + [(f"2026-{m:02d}-01", 110.0 + m) for m in range(1, 10)]
        diff = K.monthly_tile(rows, "diff")
        self.assertEqual(diff["value"], 1.0)
        yoy = K.monthly_tile(rows, "yoy")
        self.assertEqual(yoy["date"], "2026-09-01")
        self.assertAlmostEqual(yoy["value"], (119 / 109 - 1) * 100, places=3)
        self.assertEqual(K.monthly_tile([], "level")["value"], None)
        self.assertEqual(K.monthly_tile(rows, "level")["trend"], "up")

    def test_daily_change(self):
        rows = [("2026-10-01", 4.8), ("2026-10-05", 4.7), ("2026-11-04", 4.5)]
        self.assertEqual(K.daily_change(rows, 30), {"date": "2026-11-04", "value": 4.5, "chg": -0.2})
        self.assertEqual(K.daily_change([], 30), {"date": None, "value": None, "chg": None})

    def test_h_trends_reports_source_errors(self):
        def fred(sid):
            if sid == "IPMAN":
                raise SourceError("FRED", "HTTP 500")
            return [("2026-08-01", 1.0), ("2026-09-01", 2.0)], "2026-11-06T00:00:00+00:00", False

        with mock.patch.object(K.macroseries, "_fred_csv", side_effect=fred), \
                mock.patch.object(K, "h_listener", return_value={"banks": {"FED": {"score": 0.4, "stance": "hawkish", "n": 2, "last": None}}}):
            d = K.h_trends({})
        ids = [x["id"] for x in d["tiles"]]
        self.assertEqual(ids, ["jobs", "industry", "fed"])
        self.assertIsNone(d["tiles"][1]["manufacturing"]["value"])   # blank, not 0
        self.assertEqual(d["tiles"][2]["tone"]["stance"], "hawkish")
        self.assertTrue(any("HTTP 500" in e for e in d["errors"]))


# ------------------------------------------------------------------ wiring

class Wiring(unittest.TestCase):
    def test_routes_documented_and_mounted(self):
        self.assertEqual(apidoc.audit([K]), [])
        paths = {p for p, _ in app.ROUTES_GET}
        self.assertIn(r"^/api/krns/logistics$", paths)
        self.assertIn(r"^/api/krns/listener/ai$", {p for p, _ in app.ROUTES_POST})


if __name__ == "__main__":
    unittest.main()


class PortWatchResilience(unittest.TestCase):
    """The IMF service sometimes answers a valid query with 400 (2026-11-17): asked again, it answers."""

    BAD = {"error": {"code": 400, "message": "Cannot perform query. Invalid query parameters."}}

    def setUp(self):
        K._pw_block.update(until=0.0, msg="")

    def test_a_transient_400_is_retried_then_succeeds(self):
        ok = {"features": [{"attributes": {"date": "2026-11-01"}}]}
        with mock.patch.object(K, "get_json", side_effect=[self.BAD, self.BAD, ok]) as gj, mock.patch.object(K.time, "sleep"):
            self.assertEqual(K._pw_query("Daily_Ports_Data", {"where": "1=1"}), ok)
        self.assertEqual(gj.call_count, 3)

    def test_a_persistent_400_is_reported_after_the_retries(self):
        with mock.patch.object(K, "get_json", return_value=self.BAD) as gj, mock.patch.object(K.time, "sleep"), \
                self.assertRaises(SourceError):
            K._pw_query("Daily_Ports_Data", {"where": "1=1"})
        self.assertEqual(gj.call_count, K.PW_RETRIES + 1)

    def test_brazilian_port_sets_exist(self):
        self.assertEqual(set(K.GROUPS["BRP"]["ports"]), {"port1160", "port2045", "port1104", "port506", "port1002", "port1010"})
        self.assertEqual(list(K.GROUPS["SSZ"]["ports"]), ["port1160"])
