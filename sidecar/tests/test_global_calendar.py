"""CAL GLOBAL: ForexFactory / TradingView calendar parsers, FF<->TV dedupe, folding market rows into official BR/US
rows, regions and the handler path. No network: FF_XML and TV_PAYLOAD are trimmed copies of the live feeds
(nfs.faireconomy.media ff_calendar_thisweek.xml and economic-calendar.tradingview.com/events, week of 2026-11-09)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, econcal as C, globalcal as G, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import forexfactory as ff, tradingview_calendar as tv

FF_XML = """<?xml version="1.0" encoding="windows-1252"?>
<weeklyevents>
\t<event>
\t\t<title>CPI m/m</title>
\t\t<country>USD</country>
\t\t<date><![CDATA[11-10-2026]]></date>
\t\t<time><![CDATA[1:30pm]]></time>
\t\t<impact><![CDATA[High]]></impact>
\t\t<forecast><![CDATA[0.3%]]></forecast>
\t\t<previous><![CDATA[0.6%]]></previous>
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/78-us-cpi-mm]]></url>
\t</event>
\t<event>
\t\t<title>Core CPI m/m</title>
\t\t<country>USD</country>
\t\t<date><![CDATA[11-10-2026]]></date>
\t\t<time><![CDATA[1:30pm]]></time>
\t\t<impact><![CDATA[High]]></impact>
\t\t<forecast><![CDATA[0.2%]]></forecast>
\t\t<previous><![CDATA[0.3%]]></previous>
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/79-us-core-cpi-mm]]></url>
\t</event>
\t<event>
\t\t<title>French Bank Holiday</title>
\t\t<country>EUR</country>
\t\t<date><![CDATA[11-11-2026]]></date>
\t\t<time><![CDATA[7:01am]]></time>
\t\t<impact><![CDATA[Holiday]]></impact>
\t\t<forecast />
\t\t<previous />
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/396-fr-bank-holiday]]></url>
\t</event>
\t<event>
\t\t<title>German Trade Balance</title>
\t\t<country>EUR</country>
\t\t<date><![CDATA[11-09-2026]]></date>
\t\t<time><![CDATA[7:00am]]></time>
\t\t<impact><![CDATA[Low]]></impact>
\t\t<forecast><![CDATA[19.2B]]></forecast>
\t\t<previous><![CDATA[19.5B]]></previous>
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/125-ge-trade-balance]]></url>
\t</event>
\t<event>
\t\t<title>Unemployment Claims</title>
\t\t<country>USD</country>
\t\t<date><![CDATA[11-12-2026]]></date>
\t\t<time><![CDATA[1:30pm]]></time>
\t\t<impact><![CDATA[Medium]]></impact>
\t\t<forecast><![CDATA[194K]]></forecast>
\t\t<previous><![CDATA[189K]]></previous>
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/11-us-unemployment-claims]]></url>
\t</event>
\t<event>
\t\t<title>FOMC Member Waller Speaks</title>
\t\t<country>USD</country>
\t\t<date><![CDATA[11-10-2026]]></date>
\t\t<time><![CDATA[9:00am]]></time>
\t\t<impact><![CDATA[Medium]]></impact>
\t\t<forecast />
\t\t<previous />
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/7-us-fomc-member-waller-speaks]]></url>
\t</event>
\t<event>
\t\t<title>10-y Bond Auction</title>
\t\t<country>USD</country>
\t\t<date><![CDATA[11-10-2026]]></date>
\t\t<time><![CDATA[6:01pm]]></time>
\t\t<impact><![CDATA[Low]]></impact>
\t\t<forecast />
\t\t<previous><![CDATA[5.30|2.8]]></previous>
\t\t<url><![CDATA[https://www.forexfactory.com/calendar/36-us-10-y-bond-auction]]></url>
\t</event>
</weeklyevents>
""".encode("cp1252")

FF_JSON = [{"title": "CPI m/m", "country": "USD", "date": "2026-11-10T08:30:00-05:00", "impact": "High", "forecast": "0.3%",
            "previous": "0.6%"},
           {"title": "Bank Holiday", "country": "USD", "date": "2026-11-11T00:00:00-05:00", "impact": "Holiday", "forecast": "",
            "previous": ""}]


def _tv(i, title, country, when, imp, unit=None, scale=None, actual=None, forecast=None, previous=None, ticker=None):
    return {"id": str(i), "title": title, "country": country, "indicator": title, "ticker": ticker, "comment": "long text…",
            "category": "prce", "period": "Oct. 2026", "referencePeriod": "Oct 2026", "source": "Bureau of Labour Statistics",
            "source_url": "https://www.bls.gov", "actual": actual, "previous": previous, "forecast": forecast, "currency": "USD",
            "unit": unit, "scale": scale, "importance": imp, "date": when}


TV_PAYLOAD = {"status": "ok", "result": [
    _tv(1001660738403, "Inflation Rate MoM", "US", "2026-11-10T13:30:00.000Z", 1, "%", None, None, 0.3, 0.6, "ECONOMICS:USIRMM"),
    _tv(1001660738401, "Core Inflation Rate MoM", "US", "2026-11-10T13:30:00.000Z", 1, "%", None, None, 0.2, 0.3, "ECONOMICS:USCIRMM"),
    _tv(1001661148203, "Balance of Trade", "CN", "2026-11-10T03:00:00.000Z", 1, "$", "B", None, 125, 133.53, "ECONOMICS:CNBOT"),
    _tv(5, "Initial Jobless Claims", "US", "2026-11-12T13:30:00.000Z", 0, None, "K", None, 195, 189),
    _tv(6, "10-Year Note Auction", "US", "2026-11-10T18:00:00.000Z", 0, "%", None, None, None, 4.1),
    _tv(7, "Balance of Trade", "DE", "2026-11-09T07:00:00.000Z", 0, "€", "B", 18.9, 19.6, 19.5),
    _tv(8, "Services Volume MoM", "BR", "2026-11-11T12:00:00.000Z", 0, "%", None, None, -0.2, -0.1),
    {"id": "9", "title": "", "country": "US", "date": "2026-11-10T00:00:00.000Z"},  # malformed: skipped
]}


class ForexFactoryTest(unittest.TestCase):
    def test_parse_xml(self):
        rows = ff.parse_xml(FF_XML)
        self.assertEqual(len(rows), 7)
        cpi = rows[0]
        self.assertEqual((cpi["at"], cpi["date"], cpi["country"], cpi["importance"]), ("2026-11-10T13:30:00Z", "2026-11-10", "US", 3))
        self.assertEqual((cpi["forecast"]["value"], cpi["forecast"]["unit"]), (0.3, "%"))
        self.assertTrue(cpi["url"].endswith("78-us-cpi-mm"))
        hol = rows[2]
        self.assertEqual((hol["country"], hol["at"], hol["time_known"], hol["holiday"]), ("FR", None, False, True))
        de = rows[3]
        self.assertEqual((de["country"], de["forecast"]["value"], de["forecast"]["scale"]), ("DE", 19.2, "B"))
        self.assertEqual(rows[4]["forecast"]["scale"], "K")
        self.assertEqual(rows[6]["previous"], {"value": None, "scale": None, "unit": None, "text": "5.30|2.8"})
        self.assertEqual(rows[0]["id"], ff.parse_xml(FF_XML)[0]["id"])  # stable ids

    def test_parse_json_and_shape_errors(self):
        rows = ff.parse_json(FF_JSON)
        self.assertEqual((rows[0]["at"], rows[0]["country"]), ("2026-11-10T13:30:00Z", "US"))
        self.assertEqual((rows[1]["at"], rows[1]["date"]), (None, "2026-11-11"))
        self.assertRaises(ValueError, ff.parse_xml, b"<html>blocked</html>")
        self.assertRaises(ValueError, ff.parse_xml, b"not xml")
        self.assertRaises(ValueError, ff.parse_json, {"error": "x"})

    def test_missing_next_week_is_empty(self):
        with mock.patch.object(ff, "get_bytes", side_effect=SourceError(ff.SOURCE, "HTTP 404", 404)):
            self.assertEqual(ff.week("nextweek"), [])
        with mock.patch.object(ff, "get_bytes", side_effect=SourceError(ff.SOURCE, "HTTP 429", 429)):
            self.assertRaises(SourceError, ff.week, "thisweek")
        # An unreadable XML falls back to the JSON file.
        with mock.patch.object(ff, "get_bytes", side_effect=[b"<html/>", json.dumps(FF_JSON).encode()]):
            self.assertEqual(len(ff.week("thisweek")), 2)


class TradingViewCalendarTest(unittest.TestCase):
    def test_parse(self):
        rows = tv.parse(TV_PAYLOAD)
        self.assertEqual(len(rows), 7)
        cpi = rows[0]
        self.assertEqual((cpi["id"], cpi["at"], cpi["date"], cpi["importance"]), ("tv:1001660738403", "2026-11-10T13:30:00Z", "2026-11-10", 3))
        self.assertEqual(cpi["forecast"], {"value": 0.3, "unit": "%", "scale": None})
        self.assertIsNone(cpi["actual"])
        self.assertEqual(cpi["url"], "https://www.tradingview.com/symbols/ECONOMICS-USIRMM/")
        self.assertNotIn("comment", cpi)
        self.assertEqual(rows[2]["forecast"], {"value": 125.0, "unit": "$", "scale": "B"})
        self.assertEqual(rows[3]["importance"], 2)
        self.assertEqual(rows[3]["url"], tv.URL)

    def test_shape_errors(self):
        self.assertRaises(SourceError, tv.parse, {"status": "ok"})
        self.assertRaises(SourceError, tv.parse, [1, 2])
        self.assertRaises(SourceError, tv.parse, {"status": "error", "result": []})

    def test_weeks_and_request(self):
        self.assertEqual(tv.weeks(date(2026, 11, 11), date(2026, 11, 17)),
                         [(date(2026, 11, 9), date(2026, 11, 15)), (date(2026, 11, 16), date(2026, 11, 22))])
        with mock.patch.object(tv, "get_json", return_value=TV_PAYLOAD) as g:
            tv.events(date(2026, 11, 9), date(2026, 11, 15), ["US", "XX", "EU"])
        url = g.call_args[0][0]
        self.assertIn("from=2026-11-09T00:00:00.000Z&to=2026-11-15T23:59:59.000Z&countries=US,EU", url)
        self.assertEqual(g.call_args[1]["headers"]["Origin"], "https://www.tradingview.com")
        self.assertEqual(tv.events(date(2026, 11, 9), date(2026, 11, 15), ["XX"]), [])


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.tv = G.tv_events(tv.parse(TV_PAYLOAD))
        self.ff = G.ff_events(ff.parse_xml(FF_XML))

    def test_similarity(self):
        self.assertEqual(G.similarity("CPI m/m", "Inflation Rate MoM"), 1.0)
        self.assertEqual(G.similarity("Unemployment Claims", "Initial Jobless Claims"), 1.0)
        self.assertEqual(G.similarity("German Trade Balance", "Balance of Trade"), 1.0)
        self.assertEqual(G.similarity("10-y Bond Auction", "10-Year Note Auction"), 1.0)
        self.assertLess(G.similarity("CPI m/m", "Core Inflation Rate MoM"), 1.0)
        self.assertEqual(G.similarity("FOMC Member Waller Speaks", "Inflation Rate MoM"), 0.0)

    def test_ff_cross_check_and_fallback(self):
        out = G.merge_ff(self.tv, self.ff)
        by = {(e["country"], e["title"][1]): e for e in out}
        cpi = by[("US", "Inflation Rate MoM")]
        self.assertEqual(cpi["source"], "TradingView + ForexFactory")
        self.assertEqual((cpi["consensus"]["value"], cpi["consensus"]["source"], cpi["xcheck"]["value"]), (0.3, "TradingView", 0.3))
        self.assertEqual(by[("US", "Core Inflation Rate MoM")]["xcheck"]["title"], "Core CPI m/m")  # not crossed with CPI m/m
        self.assertEqual(by[("DE", "Balance of Trade")]["source"], "TradingView + ForexFactory")
        self.assertEqual(by[("US", "10-Year Note Auction")]["source"], "TradingView + ForexFactory")
        claims = by[("US", "Initial Jobless Claims")]
        self.assertEqual(claims["importance"], 2)
        # FF rows without a TradingView twin stay, labelled ForexFactory; no FF row was merged twice.
        rest = [e for e in out if e["source"] == ff.SOURCE]
        self.assertEqual(sorted(e["title"][1] for e in rest), ["FOMC Member Waller Speaks", "French Bank Holiday"])
        self.assertEqual(len(out), len(self.tv) + 2)
        # TradingView down: every FF row is listed.
        self.assertEqual(len(G.merge_ff([], self.ff)), len(self.ff))

    def test_ff_fills_missing_tv_forecast(self):
        t = [e for e in self.tv if e["title"][1] == "Inflation Rate MoM"]
        t[0]["consensus"] = None
        out = G.merge_ff(t, [e for e in self.ff if e["title"][1] == "CPI m/m"])
        self.assertEqual((out[0]["consensus"]["value"], out[0]["consensus"]["source"]), (0.3, "ForexFactory"))

    def test_official_rows_stay_authoritative(self):
        official = C.fred_events({10: ["2026-11-10"], 180: ["2026-11-12"]})
        cpi, claims = official
        cpi["prior"] = {"value": 0.65, "period": "2026-09-01", "unit": "% m/m"}
        claims["prior"] = {"value": 189000.0, "period": "2026-10-31", "unit": "pedidos"}
        claims["actual"] = {"value": 190000.0, "period": "2026-11-07", "unit": "pedidos"}
        market = G.merge_ff(self.tv, self.ff)
        rest = G.merge_official(official, market)
        self.assertEqual(cpi["source"], "FRED + TradingView")
        self.assertEqual(cpi["consensus"], {"value": 0.3, "unit": "% m/m", "scale": None, "source": "TradingView"})
        self.assertEqual(cpi["prior"]["value"], 0.65)  # official value kept
        self.assertEqual(cpi["xcheck"]["value"], 0.3)
        self.assertEqual(claims["consensus"]["value"], 195000.0)  # 195K -> claims
        self.assertEqual(claims["consensus"]["unit"], "pedidos")
        self.assertEqual(claims["actual"]["value"], 190000.0)
        self.assertEqual(claims["xcheck"]["value"], 194000.0)
        titles = [e["title"][1] for e in rest]
        self.assertNotIn("Inflation Rate MoM", titles)  # folded into the FRED row
        self.assertNotIn("Initial Jobless Claims", titles)
        self.assertIn("Core Inflation Rate MoM", titles)  # not an official release: its own row

    def test_official_match_br_and_window(self):
        rows = [{"id": "ibge:1", "title": "Pesquisa Mensal de Serviços", "at": "2026-11-11T12:00:00Z", "ref": "09/2026",
                 "ref_month": 9, "ref_year": 2026, "link": ""}]
        ev = C.ibge_events(rows)
        rest = G.merge_official(ev, self.tv)
        self.assertEqual((ev[0]["key"], ev[0]["source"]), ("PMS", "IBGE + TradingView"))
        self.assertEqual(ev[0]["consensus"]["value"], -0.2)
        self.assertEqual(ev[0]["prior"]["value"], -0.1)  # no SGS series for PMS: TradingView fills the prior
        self.assertEqual(len(rest), len(self.tv) - 1)
        late = C.ibge_events([{**rows[0], "id": "ibge:2", "at": "2026-11-11T20:00:00Z"}])
        self.assertEqual(len(G.merge_official(late, self.tv)), len(self.tv))  # 8 h apart: different release

    def test_convert(self):
        self.assertEqual(G.convert({"value": 1.3, "unit": None, "scale": "M"}, "mil anualiz.")["value"], 1300.0)
        self.assertEqual(G.convert({"value": 119, "unit": None, "scale": "K"}, "Δ mil")["value"], 119.0)
        self.assertEqual(G.convert({"value": 0.3, "unit": "%", "scale": None}, "% m/m")["unit"], "% m/m")
        self.assertEqual(G.convert({"value": 5, "unit": "$", "scale": "B"}, "mil"), {"value": 5, "unit": "$", "scale": "B"})
        self.assertIsNone(G.convert({"value": None}, "%"))

    def test_regions(self):
        self.assertEqual(G.countries_for("ALL"), ("BR", "US"))
        self.assertEqual(G.countries_for("GLOBAL", "EU"), ("EU", "DE", "FR", "IT", "ES", "NL"))
        self.assertEqual(G.countries_for("GLOBAL", "uk,jp"), ("GB", "JP"))
        self.assertIn("WLD", G.countries_for("GLOBAL"))
        self.assertRaises(ValueError, G.countries_for, "GLOBAL", "XX")
        self.assertRaises(ValueError, G.countries_for, "MARS")


class HandlerTest(unittest.TestCase):
    def setUp(self):
        store.db().execute("DELETE FROM kv WHERE k LIKE 'cal:%'")
        store.db().commit()

    def test_fixture_mode(self):
        with mock.patch.object(config, "MODE", "fixtures"):
            r = C.h_calendar({"from": "2026-10-01", "to": "2026-10-31", "region": "GLOBAL", "countries": "EU"})
            self.assertEqual((r["events"], r["countries"][0]), ([], "EU"))
            r = C.h_calendar({"from": "2026-10-01", "to": "2026-10-31", "region": "GLOBAL"})
            self.assertEqual({e["country"] for e in r["events"]}, {"BR", "US"})
            self.assertRaises(ValueError, C.h_calendar, {"region": "EU"})

    def test_global_country_without_official_sources(self):
        today = date.today()
        payload = {"status": "ok", "result": [_tv(1, "Balance of Trade", "DE", f"{today}T07:00:00.000Z", 0, "€", "B", None, 19.6, 19.5)]}
        with mock.patch.object(config, "MODE", "live"), \
                mock.patch.object(tv, "get_json", return_value=payload) as g, \
                mock.patch.object(ff, "get_bytes", return_value=FF_XML), \
                mock.patch.object(C, "_load", side_effect=AssertionError("official sources must not load")):
            r = C.h_calendar({"region": "GLOBAL", "countries": "EU", "from": today.isoformat(), "to": today.isoformat()})
            again = C.h_calendar({"region": "GLOBAL", "countries": "EU", "from": today.isoformat(), "to": today.isoformat()})
        self.assertEqual(g.call_count, 1)  # the week is cached
        self.assertEqual(len(again["events"]), len(r["events"]))
        self.assertEqual([e["title"][1] for e in r["events"] if e["source"].startswith("TradingView")], ["Balance of Trade"])
        self.assertTrue(all(e["country"] in G.GROUPS["EU"] for e in r["events"]))
        self.assertIsNone(r["sources"]["TradingView"]["error"])
        self.assertIn("ForexFactory", r["sources"])
        self.assertNotIn("janela", r["sources"])

    def test_feed_failure_keeps_official_rows(self):
        today = date.today()
        when = today.strftime("%d/%m/%Y") + " 12:00:00"
        from personalbb_worker.sources import bcb_site, fed, ibge
        row = {"id": 9, "titulo": "Índice Nacional de Preços ao Consumidor Amplo", "data_divulgacao": when, "tipo_id": 1,
               "tipo": "Divulgação de Indicadores", "nome_produto": "IPCA", "ano_referencia_inicio": today.year,
               "mes_referencia_inicio": today.month, "link": ""}
        with mock.patch.object(config, "MODE", "live"), mock.patch.object(config, "FRED_API_KEY", ""), \
                mock.patch.object(ibge, "releases", return_value=[ibge.release(row)]), \
                mock.patch.object(bcb_site, "calendar_notices", return_value=[]), \
                mock.patch.object(bcb_site, "statements", return_value=[]), \
                mock.patch.object(fed, "meetings", return_value=[]), \
                mock.patch("personalbb_worker.app._series", side_effect=ValueError("offline")), \
                mock.patch("personalbb_worker.focus.h_monthly", side_effect=ValueError("offline")), \
                mock.patch("personalbb_worker.focus.h_copom", side_effect=ValueError("offline")), \
                mock.patch.object(tv, "get_json", side_effect=SourceError(tv.SOURCE, "HTTP 403", 403)), \
                mock.patch.object(ff, "get_bytes", side_effect=SourceError(ff.SOURCE, "HTTP 429", 429)):
            r = C.h_calendar({"region": "BR", "feeds": "1"})
        self.assertIn("IPCA", [e["key"] for e in r["events"]])
        self.assertIn("HTTP 403", r["sources"]["TradingView"]["error"])
        self.assertNotIn("ForexFactory", r["sources"])  # FF has no Brazil rows: not fetched for CAL BR


if __name__ == "__main__":
    unittest.main()
