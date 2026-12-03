from _isolation import TMP as _TMP  # noqa: F401  (must come before personalbb_worker)

# ECO: FXStreet calendar parser, the third-feed merge (revised prior, survey, relevance, period labels), display
# fields, regions / presets / event-history routes and SURP's pre-release prior. No network: the payloads are trimmed
# copies of live answers (calendar-api.fxstreet.com eventDates / events/<id> / events/<id>/historical and
# economic-calendar.tradingview.com/events, week of 2026-11-30).

import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from personalbb_worker import ai_exposure, config, econcal as C, ecocal as E, globalcal as G, store, surprise as S
from personalbb_worker.net import SourceError
from personalbb_worker.sources import forexfactory as ff, fxstreet_calendar as fxs, tradingview_calendar as tv

JOLTS_ID = "9ba65d91-c2d2-4e4b-b6f3-dfe3677dc980"
FXS_PAYLOAD = [
    {"id": "34577330-dbcd-4919-bf6f-b2069cec0e24", "eventId": JOLTS_ID, "dateUtc": "2026-12-01T15:00:00Z",
     "periodDateUtc": "2026-10-01T00:00:00Z", "periodType": "MONTH", "actual": 7.739, "revised": 7.525, "consensus": 7.46,
     "ratioDeviation": 1.33, "previous": 7.523, "isBetterThanExpected": True, "name": "JOLTS Job Openings", "countryCode": "US",
     "currencyCode": "USD", "unit": None, "potency": "M", "volatility": "MEDIUM", "isAllDay": False, "isTentative": False,
     "isPreliminary": False, "isReport": False, "isSpeech": False, "categoryId": "91da97bd-d94a-4ce8-a02b-b96ee2944e4c"},
    {"id": "10b668f4-0aed-4abc-81bd-8d73aa7719db", "eventId": "3a5b7999-2b38-45a7-8318-6098026f0fa9", "dateUtc": "2026-11-30T07:00:00Z",
     "periodDateUtc": "2026-10-01T00:00:00Z", "periodType": "MONTH", "actual": 0.5, "revised": -1.8, "consensus": 1.6,
     "ratioDeviation": -0.64, "previous": -2.0, "isBetterThanExpected": False, "name": "Retail Sales (MoM)", "countryCode": "DE",
     "currencyCode": "EUR", "unit": "%", "potency": "ZERO", "volatility": "MEDIUM", "isAllDay": False, "isTentative": False,
     "isPreliminary": False, "isReport": False, "isSpeech": False, "categoryId": "e229c890-80fc-40f3-b6f4-b658f3a02635"},
    {"id": "2ac076e3-5def-44ef-9b55-716c6e89419d", "eventId": "fc4cb15f-5257-44ea-bf71-5bff50a8afe7", "dateUtc": "2026-11-30T09:30:00Z",
     "periodDateUtc": "2026-10-01T00:00:00Z", "periodType": "MONTH", "actual": 1.917, "revised": 1.873, "consensus": 2.0,
     "ratioDeviation": -0.47, "previous": 1.914, "name": "Consumer Credit", "countryCode": "UK", "currencyCode": "GBP", "unit": "£",
     "potency": "B", "volatility": "LOW", "isAllDay": False, "isTentative": False, "isPreliminary": False,
     "categoryId": "e229c890-80fc-40f3-b6f4-b658f3a02635"},
    {"id": "636b2b86-ee07-4a17-9004-cff015523e90", "eventId": "32ee61d2-b904-4383-ad26-20abb7be386c", "dateUtc": "2026-12-05T22:00:00Z",
     "periodDateUtc": None, "periodType": None, "actual": None, "revised": None, "consensus": None, "previous": None,
     "name": "Spanish Constitution Day", "countryCode": "ES", "currencyCode": "EUR", "unit": None, "potency": None,
     "volatility": "NONE", "isAllDay": True, "isTentative": False, "isPreliminary": False,
     "categoryId": "7dfaef86-c3fe-4e76-9421-8958cc2f9a0d"},
    {"id": "a1", "eventId": "b1", "dateUtc": "2026-12-02T00:30:00Z", "periodDateUtc": "2025-07-01T00:00:00Z", "periodType": "QUARTER",
     "actual": 0.3, "revised": 0.5, "consensus": 0.5, "previous": 0.4, "name": "Gross Domestic Product (QoQ)", "countryCode": "AU",
     "currencyCode": "AUD", "unit": "%", "potency": "ZERO", "volatility": "HIGH", "isAllDay": False, "isPreliminary": False,
     "categoryId": "24127f3b-edce-4dc4-afdf-0b3bd8a964be"},
    {"id": "a2", "eventId": "b2", "dateUtc": "2026-12-01T10:00:00Z", "periodDateUtc": "2026-11-01T00:00:00Z", "periodType": "MONTH",
     "actual": 3.7, "consensus": 3.9, "previous": 4.0, "revised": None, "name": "Harmonized Index of Consumer Prices (YoY)",
     "countryCode": "EMU", "currencyCode": "EUR", "unit": "%", "potency": "ZERO", "volatility": "HIGH", "isAllDay": False,
     "isPreliminary": True, "categoryId": "33303f5e-1e3c-4016-ab2d-ac87e98f57ca"},
    {"id": None, "name": "", "countryCode": "US", "dateUtc": "2026-12-01T00:00:00Z"},  # malformed: skipped
]


def _tv(i, title, country, when, imp, unit=None, scale=None, actual=None, forecast=None, previous=None, cat="lbr", ref="Oct 2026"):
    return {"id": str(i), "title": title, "country": country, "indicator": title, "ticker": None, "category": cat,
            "period": ref, "referencePeriod": ref, "source": "Agency", "source_url": "https://example.org", "actual": actual,
            "previous": previous, "forecast": forecast, "currency": "USD", "unit": unit, "scale": scale, "importance": imp, "date": when}


TV_PAYLOAD = {"status": "ok", "result": [
    _tv(1001668385001, "JOLTs Job Openings", "US", "2026-12-01T15:00:00.000Z", 1, None, "M", 7.739, 7.45, 7.525),
    _tv(1001659152701, "Retail Sales MoM Real", "DE", "2026-11-30T07:00:00.000Z", 0, "%", None, 0.5, 1.5, -1.8, "cnsm"),
    _tv(1001661641502, "Balance of Trade", "US", "2026-12-08T13:30:00.000Z", 0, "$", "B", None, None, -105, "trd"),
    _tv(7, "Inflation Rate YoY Flash", "EU", "2026-12-01T10:00:00.000Z", 1, "%", None, 3.7, 3.9, 4.0, "prce", "Nov 2026"),
    _tv(8, "S&P Global Manufacturing PMI Final", "US", "2026-12-01T14:45:00.000Z", 0, None, None, None, None, None, "bsnss", "Nov 2026"),
    _tv(9, "Fed Interest Rate Decision", "US", "2026-12-02T19:00:00.000Z", 1, "%", None, None, 4.25, 4.0, "mny", None),
]}

META = {"countryCode": "US", "category": {"id": "91da97bd-d94a-4ce8-a02b-b96ee2944e4c", "name": "Labor Market"}, "unit": None,
        "rise": "POSITIVE", "potency": "M", "periodType": "MONTH", "isReport": False, "isSpeech": False,
        "description": "JOLTS Job Openings is a survey done by the <a href=\" http://www.bls.gov/home.htm\">US Bureau of Labor Statistics</a> to help measure job vacancies.",
        "currencyCode": "USD", "source": "US Bureau of Labor Statistics", "officialSourceUrl": "https://www.bls.gov/news.release/empsit.toc.htm",
        "id": JOLTS_ID, "name": "JOLTS Job Openings"}


def _hist(n=12):
    """n monthly releases, newest first (as FXStreet answers), surprise alternating sign."""
    out = []
    d0 = date(2026, 12, 1)
    for i in range(n):
        d = d0 - timedelta(days=30 * i)
        actual = 7.0 + 0.1 * (n - i)
        out.append({"id": f"h{i}", "dateUtc": f"{d.isoformat()}T15:00:00Z", "periodDateUtc": f"{(d - timedelta(days=60)).replace(day=1).isoformat()}T00:00:00Z",
                    "actual": actual, "revised": actual - 0.01, "consensus": actual - (0.1 if i % 2 else -0.05), "previous": actual - 0.1,
                    "ratioDeviation": 0.5, "isPreliminary": False, "isBetterThanExpected": True})
    return out


def _clear():
    store.db().execute("DELETE FROM kv WHERE k LIKE 'cal:%'")
    store.db().commit()


class FxStreetParser(unittest.TestCase):
    def test_rows(self):
        rows = fxs.parse(FXS_PAYLOAD)
        self.assertEqual(len(rows), 6)
        j = rows[0]
        self.assertEqual((j["id"], j["event_id"], j["at"], j["date"], j["country"]), (
            "fxs:34577330-dbcd-4919-bf6f-b2069cec0e24", JOLTS_ID, "2026-12-01T15:00:00Z", "2026-12-01", "US"))
        self.assertEqual((j["period_label"], j["relevance"], j["importance"], j["category"]), ("Oct", 3, 2, "Labor Market"))
        self.assertEqual(j["revised"], {"value": 7.525, "unit": None, "scale": "M"})
        self.assertEqual((j["previous"]["value"], j["consensus"]["value"], j["ratio_deviation"]), (7.523, 7.46, 1.33))
        de = rows[1]
        self.assertEqual((de["unit"], de["scale"], de["relevance"]), ("%", None, 3))  # ZERO = no scale
        uk = rows[2]
        self.assertEqual((uk["country"], uk["unit"], uk["scale"], uk["relevance"]), ("GB", "£", "B", 2))
        hol = rows[3]
        # all-day: 22:00Z on 5 Dec is the local midnight of 6 Dec in Spain
        self.assertEqual((hol["date"], hol["at"], hol["time_known"], hol["holiday"], hol["relevance"]), ("2026-12-06", None, False, True, 1))
        au = rows[4]
        self.assertEqual((au["period_date"], au["period_label"]), ("2026-07-01", "Q3"))  # FXStreet's year-off quarter fixed
        eu = rows[5]
        self.assertEqual((eu["country"], eu["preliminary"], eu["period_label"]), ("EU", True, "Nov"))

    def test_shape_errors_and_request(self):
        self.assertRaises(SourceError, fxs.parse, {"error": "x"})
        self.assertRaises(SourceError, fxs.parse_history, {"x": 1})
        self.assertRaises(SourceError, fxs.parse_meta, [])
        self.assertRaises(ValueError, fxs.history, "../etc")
        with mock.patch.object(fxs, "get_json", return_value=FXS_PAYLOAD) as g:
            fxs.events(date(2026, 11, 30), date(2026, 12, 6), ["US", "EU", "GB", "XX"])
        url = g.call_args[0][0]
        self.assertIn("/eventDates/2026-11-30T00:00:00Z/2026-12-06T23:59:59Z?volatilities=NONE&volatilities=LOW", url)
        self.assertTrue(url.endswith("&countries=US&countries=EMU&countries=UK"))
        self.assertEqual(g.call_args[1]["headers"]["Origin"], "https://www.fxstreet.com")
        self.assertEqual(fxs.events(date(2026, 11, 30), date(2026, 12, 6), ["XX"]), [])
        with mock.patch.object(fxs, "get_json", return_value=FXS_PAYLOAD) as g:
            fxs.events(date(2026, 11, 30), date(2026, 12, 6))
        self.assertNotIn("countries=", g.call_args[0][0])

    def test_history_and_meta(self):
        h = fxs.parse_history(_hist(3))
        self.assertEqual([x["date"] for x in h], sorted(x["date"] for x in h))  # oldest first
        self.assertEqual(set(h[0]), {"id", "at", "date", "period_date", "actual", "consensus", "previous", "revised",
                                     "ratio_deviation", "preliminary", "better"})
        m = fxs.parse_meta(META)
        self.assertEqual((m["country"], m["category"], m["scale"], m["rise"], m["agency"]),
                         ("US", "Labor Market", "M", "POSITIVE", "US Bureau of Labor Statistics"))
        self.assertNotIn("<a", m["description"])
        self.assertEqual(fxs.period_label("2026-07-01", "QUARTER"), "Q3")
        self.assertEqual(fxs.period_label("2026-11-27T00:00:00Z", "DAY"), "Nov 27")
        self.assertEqual(fxs.period_label("2026-01-01", "YEAR"), "2026")
        self.assertIsNone(fxs.period_label(None, "MONTH"))
        self.assertEqual(fxs.fix_period_year("2026-12-05T00:00:00Z", "MONTH", date(2026, 12, 4)), "2026-12-01")
        self.assertEqual(fxs.fix_period_year("2026-12-01T00:00:00Z", "MONTH", date(2027, 1, 10)), "2026-12-01")
        # Surveys naming the coming month keep its year (BSI / GfK for December released in late November).
        self.assertEqual(fxs.fix_period_year("2026-12-01T00:00:00Z", "MONTH", date(2026, 11, 24)), "2026-12-01")
        self.assertEqual(fxs.fix_period_year("2025-12-01T00:00:00Z", "MONTH", date(2026, 11, 26)), "2026-12-01")
        self.assertEqual(fxs.fix_period_year("2027-01-01T00:00:00Z", "MONTH", date(2026, 12, 20)), "2027-01-01")
        self.assertEqual(fxs.fix_period_year("2025-07-01T00:00:00Z", "QUARTER", date(2026, 11, 5)), "2026-07-01")  # AU Q3 a year off
        self.assertEqual(fxs.fix_period_year("2026-10-01", "QUARTER", date(2027, 2, 26)), "2026-10-01")


class Labels(unittest.TestCase):
    def test_ref_label(self):
        cases = {"Nov 2026": "Nov", "Nov. 2026": "Nov", "10/2026": "Oct", "Q3 2026": "Q3", "3T2026": "Q3", "4 Dec 2026": "Dec 4",
                 "w/o Nov. 30, 2026": "Nov 30", "Dec. 7, 2026": "Dec 7", "2026": "2026", "H1 2026": "H1", "R8/2026": None, "": None}
        for ref, want in cases.items():
            self.assertEqual(G.ref_label(ref)[0], want, ref)
        self.assertTrue(G.ref_label("Q1 2026")[1])

    def test_stage_and_period_label(self):
        self.assertEqual(G.stage_suffix("S&P Global Manufacturing PMI Final"), "F")
        self.assertEqual(G.stage_suffix("Inflation Rate YoY Flash"), "P")
        self.assertEqual(G.stage_suffix("GDP Growth Rate QoQ Adv", quarterly=True), "A")
        self.assertEqual(G.stage_suffix("GDP Growth Rate QoQ 2nd Est", quarterly=True), "S")
        self.assertEqual(G.stage_suffix("Durable Goods Orders Adv"), "P")
        self.assertEqual(G.stage_suffix("Retail Sales", preliminary=True), "P")
        self.assertIsNone(G.stage_suffix("ISM Services PMI"))
        ev = {"title": ["x", "GDP Growth Rate QoQ Adv"], "ref": "Q1 2026", "kind": "release"}
        self.assertEqual(G.period_label(ev), "Q1 A")
        self.assertEqual(G.period_label({"title": ["x", "S&P Global Composite PMI Final"], "ref": "Apr 2026"}), "Apr F")
        self.assertEqual(G.period_label({"title": ["x", "Fed Interest Rate Decision"], "ref": None, "kind": "decision",
                                         "date": "2026-12-09"}), "Dec 9")
        # official row: the suffix comes from the market twin's title
        self.assertEqual(G.period_label({"title": ["Michigan", "Michigan consumer sentiment"], "ref": "Dec 2026",
                                         "market_title": "Michigan Consumer Sentiment Prel"}), "Dec P")

    def test_value_text(self):
        self.assertEqual(G.value_text({"value": -137.0, "unit": "$", "scale": "B"}, 1), "-$137.0b")
        self.assertEqual(G.value_text({"value": -7874, "unit": None, "scale": "M"}, 0), "-7874m")
        self.assertEqual(G.value_text({"value": 0.3, "unit": "%"}, 1), "0.3%")
        self.assertEqual(G.value_text({"value": 195, "unit": None, "scale": "K"}, 0), "195k")
        self.assertEqual(G.value_text({"value": 12.6, "unit": "BRL", "scale": "B"}, 1), "12.6b BRL")
        self.assertEqual(G.value_text({"value": 190000.0, "unit": "pedidos"}, 1), "190k")
        self.assertEqual(G.value_text({"value": -0.0001, "unit": "%"}, 1), "0.0%")
        self.assertIsNone(G.value_text({"value": None}, 1))
        # the row's decimals never add precision a figure does not have
        self.assertEqual(G.value_text({"value": 8.6, "unit": None, "scale": "B"}, 3), "8.6b")
        self.assertEqual(G.value_text({"value": 9.32, "unit": None, "scale": "B"}, 3), "9.32b")
        self.assertEqual(G.value_text({"value": 55, "unit": None}, 2), "55.0")


class Merge(unittest.TestCase):
    def setUp(self):
        self.tv = G.tv_events(tv.parse(TV_PAYLOAD))
        self.fx = G.fxs_events(fxs.parse(FXS_PAYLOAD))

    def test_parse_feeds(self):
        self.assertEqual(G.parse_feeds("1"), ("tv", "ff"))
        self.assertEqual(G.parse_feeds(None), ())
        self.assertEqual(G.parse_feeds("", "GLOBAL"), ("tv", "ff"))
        self.assertEqual(G.parse_feeds("all"), ("tv", "ff", "fxs"))
        self.assertEqual(G.parse_feeds("fxs,tv"), ("fxs", "tv"))
        self.assertRaises(ValueError, G.parse_feeds, "bloomberg")

    def test_fxstreet_twin_brings_revised_prior_and_survey(self):
        out = G.merge_fxs(self.tv, self.fx)
        by = {(e["country"], e["title"][1]): e for e in out}
        j = by[("US", "JOLTs Job Openings")]
        self.assertEqual(j["source"], "TradingView + FXStreet")
        self.assertEqual((j["prior"]["value"], j["prior"]["source"]), (7.523, "FXStreet"))  # first-reported prior
        self.assertEqual(j["revised"]["value"], 7.525)
        self.assertEqual(j["xprior"]["value"], 7.525)  # TradingView's previous (already revised) kept aside
        self.assertEqual((j["relevance"], j["relevance_src"], j["event_id"]), (3, "FXStreet volatility", JOLTS_ID))
        de = by[("DE", "Retail Sales MoM Real")]
        self.assertEqual((de["revised"]["value"], de["prior"]["value"]), (-1.8, -2.0))
        eu = by[("EU", "Inflation Rate YoY Flash")]
        self.assertEqual(eu["source"], "TradingView + FXStreet")  # HICP = euro-area inflation
        self.assertTrue(eu["preliminary"])
        # FXStreet rows without a twin are their own rows; nothing merged twice
        rest = sorted(e["title"][1] for e in out if e["source"] == fxs.SOURCE)
        self.assertEqual(rest, ["Consumer Credit", "Gross Domestic Product (QoQ)", "Spanish Constitution Day"])
        self.assertEqual(len(out), len(self.tv) + 3)
        G.decorate(out)
        j = next(e for e in out if e["title"][1] == "JOLTs Job Openings")
        self.assertEqual(j["survey"], {"value": 7.46, "unit": None, "scale": "M", "source": "FXStreet consensus", "text": "7.46m"})
        self.assertEqual(j["consensus"]["value"], 7.45)  # TradingView's forecast stays the consensus
        self.assertEqual((j["period_label"], j["category"], j["currency"], j["event_key"]), ("Oct", "labor", "USD", f"fxs:{JOLTS_ID}"))
        self.assertEqual((j["actual"]["text"], j["prior"]["text"], j["revised"]["text"]), ("7.739m", "7.523m", "7.525m"))
        eu = next(e for e in out if e["title"][1] == "Inflation Rate YoY Flash")
        self.assertEqual((eu["period_label"], eu["relevance"]), ("Nov P", 4))
        uk = next(e for e in out if e["title"][1] == "Consumer Credit")
        self.assertEqual((uk["survey"]["text"], uk["revised"]["text"], uk["country"], uk["currency"]), ("£2.0b", "£1.873b", "GB", "GBP"))
        hol = next(e for e in out if e["title"][1] == "Spanish Constitution Day")
        self.assertEqual((hol["kind"], hol["category"], hol["relevance"]), ("holiday", "holiday", 1))
        trade = next(e for e in out if e["country"] == "US" and e["title"][1] == "Balance of Trade")
        self.assertEqual((trade["prior"]["text"], trade["relevance"], trade["relevance_src"], trade["category"]),
                         ("-$105b", 3, "TradingView importance (1–3) + 1", "trade"))  # TradingView 0 = medium
        fed = next(e for e in out if e["title"][1] == "Fed Interest Rate Decision")
        self.assertEqual((fed["category"], fed["period_label"]), ("cb", None))
        pmi = next(e for e in out if e["title"][1] == "S&P Global Manufacturing PMI Final")
        self.assertEqual((pmi["period_label"], pmi["survey"], pmi["category"]), ("Nov F", None, "activity"))

    def test_scale_conversion_and_value_tie_break(self):
        self.assertEqual(G.rescale({"value": 7.525, "scale": "M"}, "K")["value"], 7525.0)
        self.assertEqual(G.rescale({"value": 7.525, "scale": "M"}, None), {"value": 7.525, "scale": "M"})
        t = G.tv_events(tv.parse({"status": "ok", "result": [
            _tv(1, "JOLTs Job Openings", "US", "2026-12-01T15:00:00.000Z", 1, None, "K", 7739, 7450, 7525)]}))
        out = G.merge_fxs(t, [e for e in self.fx if e["event_id"] == JOLTS_ID])
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["revised"]["value"], out[0]["revised"]["scale"]), (7525.0, "K"))
        self.assertAlmostEqual(out[0]["prior"]["value"], 7523.0)
        # two FXStreet rows at the same minute: titles + equal values pick the right twin
        a = G.fxs_events(fxs.parse([{**FXS_PAYLOAD[5], "id": "x1", "eventId": "e1"},
                                    {**FXS_PAYLOAD[5], "id": "x2", "eventId": "e2", "name": "Core Harmonized Index of Consumer Prices (YoY)",
                                     "actual": 2.4, "consensus": 2.6, "previous": 2.6}]))
        t2 = G.tv_events(tv.parse({"status": "ok", "result": [
            _tv(11, "Core Inflation Rate YoY Flash", "EU", "2026-12-01T10:00:00.000Z", 1, "%", None, 2.4, 2.6, 2.5, "prce", "Nov 2026"),
            _tv(12, "Inflation Rate YoY Flash", "EU", "2026-12-01T10:00:00.000Z", 1, "%", None, 3.7, 3.9, 4.0, "prce", "Nov 2026")]}))
        out = G.merge_fxs(t2, a)
        self.assertEqual({e["title"][1]: e.get("event_id") for e in out}, {"Core Inflation Rate YoY Flash": "e2", "Inflation Rate YoY Flash": "e1"})
        # FXStreet's unit-less figures take the twin's currency ('$9.32b', not '9.32b' beside '$9.318b')
        bt = G.fxs_events(fxs.parse([{**FXS_PAYLOAD[0], "id": "x3", "eventId": "e3", "name": "Trade Balance", "countryCode": "BR",
                                      "currencyCode": "BRL", "actual": None, "revised": None, "consensus": 8.6, "previous": 9.32,
                                      "potency": "B", "dateUtc": "2026-12-01T18:00:00Z"}]))
        t3 = G.tv_events(tv.parse({"status": "ok", "result": [
            _tv(13, "Balance of Trade", "BR", "2026-12-01T18:00:00.000Z", 1, "$", "B", None, 8.626, 9.318, "trd")]}))
        out = G.decorate(G.merge_fxs(t3, bt))
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["prior"]["text"], out[0]["xprior"]["text"], out[0]["survey"]["text"]), ("$9.32b", "$9.318b", "$8.6b"))

    def test_official_row_gets_ref_revised_and_relevance(self):
        official = C.fred_events({192: ["2026-12-01"]})
        official[0]["prior"] = {"value": 7525.0, "period": "2026-09-01", "unit": "mil"}
        market = G.merge_fxs(self.tv, self.fx)
        G.merge_official(official, market)
        e = official[0]
        self.assertEqual((e["ref"], e["event_id"], e["relevance"]), ("Oct 2026", JOLTS_ID, 3))
        self.assertEqual(e["revised"], {"value": 7525.0, "unit": "mil", "scale": None, "source": "FXStreet"})
        self.assertEqual(e["consensus"]["value"], 7450.0)  # TradingView's 7.45 M in thousands
        self.assertEqual(e["source"], "FRED + TradingView + FXStreet")  # every feed whose figures the row shows
        G.decorate(official)
        self.assertEqual((e["period_label"], e["category"], e["event_key"]), ("Oct", "labor", f"fxs:{JOLTS_ID}"))
        self.assertEqual(e["survey"]["source"], "FXStreet consensus")
        self.assertAlmostEqual(e["survey"]["value"], 7460.0)

    def test_regions_groups(self):
        self.assertEqual(G.countries_for("GLOBAL", "G7"), ("US", "JP", "DE", "GB", "FR", "IT", "CA"))
        self.assertIn("PL", G.countries_for("GLOBAL", "EA,PL"))
        self.assertEqual(G.countries_for("GLOBAL", "brics")[:5], ("BR", "RU", "IN", "CN", "ZA"))
        self.assertEqual(G.countries_for("GLOBAL", "EU"), ("EU", "DE", "FR", "IT", "ES", "NL"))  # legacy group unchanged
        self.assertIn("VN", G.countries_for("GLOBAL"))
        self.assertRaises(ValueError, G.countries_for, "GLOBAL", "ZZ")


class Routes(unittest.TestCase):
    def setUp(self):
        _clear()

    def test_regions_route(self):
        r = E.h_regions({})
        world = r["tree"][0]
        self.assertEqual([c["id"] for c in world["children"]], ["AMER", "EUROPE", "APAC", "MEA"])
        self.assertEqual(r["unplaced"], [])
        self.assertEqual(sorted(world["codes"]), sorted(G.ALL_COUNTRIES))
        for code in world["codes"]:
            c = r["countries"][code]
            self.assertTrue(c["name"][0] and c["name"][1] and c["feeds"], code)
        self.assertEqual({g["id"] for g in r["groups"]}, {"G7", "G20", "EU27", "EA", "EM", "BRICS"})
        self.assertEqual(r["countries"]["BR"]["official"], ["IBGE", "BCB (Copom, Focus)"])
        self.assertEqual(r["countries"]["PL"]["feeds"], ["fxs"])

    def test_presets_route_queries_are_valid(self):
        p = E.h_presets({})
        self.assertEqual([x["id"] for x in p["presets"]], ["all", "cb", "auctions", "market_moving", "BR", "US", "EA", "G7"])
        self.assertEqual(p["presets"][0]["name"], ["Todas as divulgações econômicas", "All Economic Releases"])
        with mock.patch.object(config, "MODE", "fixtures"):
            for x in p["presets"]:
                r = C.h_calendar({**x["query"], "from": "2026-11-30", "to": "2026-12-06"})
                self.assertTrue(r["fixture"], x["id"])
        self.assertIn("auctions", {c["id"] for c in p["categories"]})

    def test_calendar_with_three_feeds_and_filters(self):
        today = date.today()
        mon = today - timedelta(days=today.weekday())
        # shift the fixtures into the current week so the cache TTL logic and windows are exercised as live
        def shift(s):
            d = date.fromisoformat(s[:10]) - date(2026, 11, 30) + mon
            return d.isoformat() + s[10:]
        tvp = {"status": "ok", "result": [{**r, "date": shift(r["date"])} for r in TV_PAYLOAD["result"]]}
        fxp = [{**r, "dateUtc": shift(r["dateUtc"])} for r in FXS_PAYLOAD if r.get("dateUtc")]
        q = {"region": "GLOBAL", "countries": "US,EU,DE,GB", "feeds": "all", "from": mon.isoformat(), "to": (mon + timedelta(days=6)).isoformat()}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "FRED_API_KEY", ""), \
                mock.patch.object(tv, "get_json", return_value=tvp), \
                mock.patch.object(ff, "get_bytes", side_effect=SourceError(ff.SOURCE, "HTTP 429", 429)), \
                mock.patch.object(fxs, "get_json", return_value=fxp) as gf, \
                mock.patch("personalbb_worker.app._series", side_effect=ValueError("offline")), \
                mock.patch("personalbb_worker.econcal.fed.meetings", return_value=[]):
            r = C.h_calendar(q)
            again = C.h_calendar({**q, "relevance": "4"})
            cb = C.h_calendar({**q, "category": "cb"})
            self.assertRaises(ValueError, C.h_calendar, {**q, "relevance": "9"})
            self.assertRaises(ValueError, C.h_calendar, {**q, "category": "sports"})
            self.assertRaises(ValueError, C.h_calendar, {**q, "feeds": "nope"})
        self.assertEqual(gf.call_count, 1)  # the FXStreet week is cached like TradingView's
        self.assertEqual(r["feeds"], ["tv", "ff", "fxs"])
        self.assertIsNone(r["sources"]["FXStreet"]["error"])
        j = next(e for e in r["events"] if e["title"][1] == "JOLTs Job Openings")
        for k in ("period_label", "relevance", "relevance_src", "category", "currency", "unit", "scale", "digits", "survey",
                  "revised", "event_key"):
            self.assertIn(k, j)
        self.assertEqual(j["revised"]["value"], 7.525)
        self.assertTrue(all(e["relevance"] == 4 for e in again["events"]) and again["events"])
        self.assertTrue(all(e["category"] == "cb" for e in cb["events"]) and cb["events"])
        self.assertNotIn("Consumer Credit", [e["title"][1] for e in r["events"] if e["country"] != "GB"])

    def test_legacy_feeds_never_call_fxstreet(self):
        today = date.today()
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(tv, "get_json", return_value={"status": "ok", "result": []}), \
                mock.patch.object(ff, "get_bytes", side_effect=SourceError(ff.SOURCE, "HTTP 429", 429)), \
                mock.patch.object(fxs, "get_json", side_effect=AssertionError("FXStreet must not be called")):
            r = C.h_calendar({"region": "GLOBAL", "countries": "DE", "from": today.isoformat(), "to": today.isoformat()})
        self.assertEqual(r["feeds"], ["tv", "ff"])
        self.assertNotIn("FXStreet", r["sources"])

    def test_cal_kv_namespace_is_public(self):
        self.assertEqual(ai_exposure.kv_class(f"cal:fxs:hist:{JOLTS_ID}"), ai_exposure.PUBLIC)
        self.assertEqual(ai_exposure.kv_class("cal:fxs:2026-11-30:*"), ai_exposure.PUBLIC)

    def test_routes_registered(self):
        from personalbb_worker import app
        pats = {p for p, _ in E.ROUTES_GET}
        self.assertEqual(pats, {r"^/api/calendar/regions$", r"^/api/calendar/presets$", r"^/api/calendar/event$"})
        for p, fn in E.ROUTES_GET:
            self.assertTrue(any(fn is f for _, f in app.ROUTES_GET), p)


class EventHistory(unittest.TestCase):
    def setUp(self):
        _clear()
        conn = S._db()
        conn.execute("DELETE FROM surprise_consensus")
        conn.execute("DELETE FROM surprise_release")
        conn.commit()

    def test_parse_key(self):
        self.assertEqual(E.parse_key(f"fxs:{JOLTS_ID}", None, None)["event_id"], JOLTS_ID)
        self.assertEqual(E.parse_key(JOLTS_ID.upper(), None, None)["event_id"], JOLTS_ID)
        k = E.parse_key("US:CPI", None, None)
        self.assertEqual((k["indicator"], k["country"], k["official_key"]), ("US:CPI", "US", "CPI"))
        k = E.parse_key("US:tv:ism-services-pmi", None, None)
        self.assertEqual((k["indicator"], k["title"], k["official_key"]), ("US:tv:ism-services-pmi", "ism services pmi", None))
        self.assertEqual(E.parse_key("tv:1001", "uk", "Consumer Credit")["country"], "GB")
        self.assertRaises(ValueError, E.parse_key, "tv:1001", None, None)

    def test_fxstreet_history_with_surprise_and_z(self):
        hist = _hist(12)
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(fxs, "get_json", side_effect=lambda url, *a, **k: hist if url.endswith("/historical") else META):
            r = E.h_event({"key": f"fxs:{JOLTS_ID}", "n": "5"})
            again = E.h_event({"key": f"fxs:{JOLTS_ID}"})
        self.assertEqual((r["event_id"], r["country"], r["title"][1], r["category"]), (JOLTS_ID, "US", "JOLTS Job Openings", "labor"))
        self.assertEqual((r["series"], r["series_cmd"]), ("FRED:JTSJOL", "SERIES FRED:JTSJOL"))  # official JOLTS key
        self.assertEqual(len(r["rows"]), 5)
        self.assertEqual(r["order"], "newest_first")
        top = r["rows"][0]
        self.assertEqual(top["date"], "2026-12-01")
        self.assertAlmostEqual(top["surprise"], top["actual"]["value"] - top["survey"]["value"])
        self.assertEqual(top["survey"]["source"], "FXStreet consensus")
        self.assertIsNotNone(top["surprise_z"])  # 11 earlier surprises ≥ MIN_N
        self.assertIsNone(again["rows"][-1]["surprise_z"])  # the oldest has no earlier surprises
        self.assertEqual(r["stats"]["n"], 12)
        self.assertTrue(top["actual"]["text"].endswith("m"))
        self.assertIsNone(r["error"])
        self.assertIsNone(r["next"])  # the week lookup failed (not a list): `next` stays empty, no error

    def test_next_release_by_id(self):
        _clear()
        soon = date.today() + timedelta(days=2)
        week = [{**FXS_PAYLOAD[0], "id": "n1", "dateUtc": f"{soon}T15:00:00Z", "actual": None, "revised": None, "consensus": 7.5}]

        def answer(url, *a, **k):
            return _hist(3) if url.endswith("/historical") else week if "/eventDates/" in url else META
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(fxs, "get_json", side_effect=answer):
            r = E.h_event({"key": f"fxs:{JOLTS_ID}"})
        self.assertEqual((r["next"]["date"], r["next"]["consensus"]["value"]), (soon.isoformat(), 7.5))

    def test_surp_rows_join_and_fill(self):
        conn = S._db()
        ev = {"id": "x", "key": "IPCA", "country": "BR", "date": "2026-11-10", "at": "2026-11-10T12:00:00Z", "title": ["IPCA", "IPCA"],
              "kind": "release", "importance": 3, "source": "IBGE", "ref": "10/2026",
              "consensus": {"value": 0.25, "unit": "% a.m.", "source": "Focus"}, "actual": None, "prior": {"value": 0.48, "unit": "% a.m."}}
        S.record(conn, [ev], datetime(2026, 11, 9, 12, tzinfo=timezone.utc))
        S.record(conn, [{**ev, "actual": {"value": 0.18, "unit": "% a.m.", "period": "2026-10-01"}, "prior": {"value": 0.5, "unit": "% a.m."}}],
                 datetime(2026, 11, 10, 13, tzinfo=timezone.utc))
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(fxs, "get_json", side_effect=SourceError(fxs.SOURCE, "HTTP 401", 401)):
            r = E.h_event({"key": "BR:IPCA"})
        self.assertEqual((r["indicator"], r["source"], r["series"]), ("BR:IPCA", "SURP", "SGS:433"))
        row = r["rows"][0]
        self.assertEqual((row["period_label"], row["survey"]["value"], row["actual"]["value"]), ("Oct", 0.25, 0.18))
        self.assertEqual((row["prior"]["value"], row["revised"]["value"]), (0.48, 0.5))  # pre-release prior, revised apart
        self.assertTrue(row["survey"]["source"].startswith("SURP (Focus"))
        self.assertAlmostEqual(row["surprise"], -0.07)
        self.assertIn("HTTP 401", r["error"])

    def test_search_by_country_and_title_then_nothing(self):
        today = date.today()
        soon = today + timedelta(days=1)
        payload = [{**FXS_PAYLOAD[1], "dateUtc": f"{today - timedelta(days=1)}T07:00:00Z"},  # published: not `next`
                   {**FXS_PAYLOAD[1], "id": "n2", "dateUtc": f"{soon}T07:00:00Z", "actual": None, "revised": None}]
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(fxs, "get_json", side_effect=lambda url, *a, **k: (
                    payload if "/eventDates/" in url else _hist(3) if url.endswith("/historical") else
                    {**META, "id": "3a5b7999-2b38-45a7-8318-6098026f0fa9", "name": "Retail Sales (MoM)", "countryCode": "DE"})):
            r = E.h_event({"key": "tv:1001659152701", "country": "DE", "title": "Retail Sales MoM Real"})
            self.assertEqual(r["event_id"], "3a5b7999-2b38-45a7-8318-6098026f0fa9")
            self.assertEqual(r["next"]["date"], soon.isoformat())
            self.assertRaises(LookupError, E.h_event, {"key": "x", "country": "DE", "title": "Weather on Mars"})


class SurpPrior(unittest.TestCase):
    def setUp(self):
        self.conn = S._db()
        self.conn.execute("DELETE FROM surprise_consensus")
        self.conn.execute("DELETE FROM surprise_release")
        self.conn.commit()

    def ev(self, prior, revised=None):
        return {"id": "x", "key": "CLAIMS", "country": "US", "date": "2026-12-10", "at": "2026-12-10T13:30:00Z",
                "title": ["Claims", "Claims"], "kind": "release", "importance": 2, "source": "FRED", "ref": None, "consensus": None,
                "actual": None, "prior": {"value": prior, "unit": "pedidos"} if prior is not None else None,
                "revised": {"value": revised, "unit": "pedidos"} if revised is not None else None, "xcheck": None}

    def rel(self):
        return dict(self.conn.execute("SELECT * FROM surprise_release WHERE rid='US:CLAIMS@2026-12-10'").fetchone())

    def test_pre_release_prior_kept_and_revised_apart(self):
        S.record(self.conn, [self.ev(189000)], datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
        S.record(self.conn, [self.ev(191000)], datetime(2026, 12, 8, 12, tzinfo=timezone.utc))  # a newer prior before the release
        r = self.rel()
        self.assertEqual((r["prior"], r["prior_seen_at"], r["prior_revised"]), (191000.0, "2026-12-08T12:00:00Z", None))
        S.record(self.conn, [self.ev(193000)], datetime(2026, 12, 10, 14, tzinfo=timezone.utc))  # after the release
        r = self.rel()
        self.assertEqual((r["prior"], r["prior_revised"], r["prior_revised_unit"]), (191000.0, 193000.0, "pedidos"))
        S.record(self.conn, [self.ev(193000, revised=192500)], datetime(2026, 12, 10, 15, tzinfo=timezone.utc))
        self.assertEqual(self.rel()["prior_revised"], 192500.0)  # the source's own revised value wins
        S.record(self.conn, [self.ev(None)], datetime(2026, 12, 10, 16, tzinfo=timezone.utc))
        self.assertEqual(self.rel()["prior"], 191000.0)  # a missing prior never blanks it

    def test_first_seen_after_cutoff_keeps_first_prior(self):
        S.record(self.conn, [self.ev(193000)], datetime(2026, 12, 10, 14, tzinfo=timezone.utc))
        r = self.rel()
        self.assertEqual((r["prior"], r["prior_seen_at"], r["prior_revised"]), (193000.0, "2026-12-10T14:00:00Z", None))

    def test_columns_added_to_an_old_table(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(surprise_release)")}
        self.assertTrue({"prior_seen_at", "prior_revised", "prior_revised_unit", "prior_revised_seen_at"} <= cols)


if __name__ == "__main__":
    unittest.main()
