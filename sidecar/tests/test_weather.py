"""CLOCK weather: WMO code mapping, city parsing, Open-Meteo response parsing, per-city cache (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import json
import unittest
import urllib.parse
from unittest import mock

from personalbb_worker import store
from personalbb_worker import weather as W
from personalbb_worker.net import SourceError


def _loc(temp=19.7, code=51, is_day=1, hi=20.3, lo=16.3, t="2026-10-29T14:15", off=-10800, tz="America/Sao_Paulo"):
    return {"latitude": -23.51, "longitude": -46.61, "utc_offset_seconds": off, "timezone": tz,
            "current_units": {"temperature_2m": "°C"},
            "current": {"time": t, "interval": 900, "temperature_2m": temp, "weather_code": code, "is_day": is_day},
            "daily_units": {"temperature_2m_max": "°C"},
            "daily": {"time": [t[:10]], "temperature_2m_max": [hi], "temperature_2m_min": [lo]}}


class DescribeTest(unittest.TestCase):
    def test_codes_to_icons(self):
        self.assertEqual(W.describe(0, True)[2], "sun")
        self.assertEqual(W.describe(1, False)[2], "moon")
        self.assertEqual(W.describe(2, True)[2], "suncloud")
        self.assertEqual(W.describe(2, False)[2], "clouds")
        self.assertEqual(W.describe(3, True)[2], "cloud")
        self.assertEqual(W.describe(3, False)[2], "cloud")
        self.assertEqual(W.describe(45, True)[2], "fog")
        for c in (51, 57, 61, 67, 80, 82):
            self.assertEqual(W.describe(c, True)[2], "rain", c)
        for c in (71, 75, 77, 85, 86):
            self.assertEqual(W.describe(c, False)[2], "snow", c)
        for c in (95, 96, 99):
            self.assertEqual(W.describe(c, True)[2], "storm", c)

    def test_descriptions_bilingual_and_unknown(self):
        self.assertEqual(W.describe(0, True)[:2], ("Céu limpo", "Clear sky"))
        self.assertEqual(W.describe(63, None), ("Chuva moderada", "Moderate rain", "rain"))
        self.assertEqual(W.describe("3", True)[2], "cloud")
        self.assertEqual(W.describe(None, True), (None, None, None))
        self.assertEqual(W.describe(42, True), (None, None, None))
        self.assertEqual(W.describe("x", True), (None, None, None))
        self.assertEqual(W.describe(0, None)[2], "sun")  # unknown day/night: day icon

    def test_every_code_has_both_languages(self):
        for code, (pt, en, kind) in W.WMO.items():
            self.assertTrue(pt and en and kind, code)


class ParseCitiesTest(unittest.TestCase):
    def test_default_and_ids(self):
        self.assertEqual(W.parse_cities(""), (W.DEFAULT, []))
        self.assertEqual(W.parse_cities(None)[0], ["SAO", "NYC", "LON", "HKG", "SYD"])
        self.assertEqual(W.parse_cities("NYC,LON TYO"), (["NYC", "LON", "TYO"], []))

    def test_names_aliases_and_multiword(self):
        self.assertEqual(W.parse_cities("new york, são paulo")[0], ["NYC", "SAO"])
        self.assertEqual(W.parse_cities("SAO PAULO HONG KONG RIO DE JANEIRO")[0], ["SAO", "HKG", "RIO"])
        self.assertEqual(W.parse_cities("MEXICO CITY BUENOS AIRES CIDADE DO MEXICO")[0], ["MEX", "BUE"])
        self.assertEqual(W.parse_cities("LONDRES TOQUIO ZURIQUE SINGAPURA XANGAI")[0], ["LON", "TYO", "ZRH", "SIN", "SHA"])
        self.assertEqual(W.parse_cities("TOK HK SP")[0], ["TYO", "HKG", "SAO"])

    def test_unknown_and_repeats(self):
        ids, unknown = W.parse_cities("XYZ NYC NY NEWYORK")
        self.assertEqual(ids, ["NYC"])
        self.assertEqual(unknown, ["XYZ"])
        self.assertEqual(W.parse_cities("ATLANTIS")[0], [])
        self.assertEqual(len(W.parse_cities(" ".join(c[0] for c in W.CITIES))[0]), W.MAX_CITIES)

    def test_cities_past_the_limit_are_reported_not_dropped_silently(self):
        toks = "SAO RIO BSB NYC CHI YTO MEX BUE SCL LON PAR FRA ZRH DXB XYZ"
        ids, unknown, dropped = W.resolve_cities(toks)
        self.assertEqual(len(ids), W.MAX_CITIES)
        self.assertEqual(ids[-1], "FRA")
        self.assertEqual(unknown, ["XYZ"])
        self.assertEqual(dropped, ["ZRH", "DXB"])
        self.assertEqual(W.parse_cities(toks), (ids, ["XYZ"]))
        self.assertEqual(W.resolve_cities("NYC NY LON"), (["NYC", "LON"], [], []))  # repeats never count towards the limit
        self.assertEqual(W.resolve_cities(""), (W.DEFAULT, [], []))

    def test_catalogue_is_consistent(self):
        ids = [c[0] for c in W.CITIES]
        self.assertEqual(len(ids), len(set(ids)))
        for c in W.CITIES:
            self.assertIn("/", c[4])
            self.assertTrue(-90 <= c[5] <= 90 and -180 <= c[6] <= 180, c[0])
        for cid in W.DEFAULT:
            self.assertIn(cid, W.BY_ID)
        for name in ("Frankfurt", "Auckland", "Chicago", "Dubai", "Mumbai", "Santiago", "Toronto", "Paris", "Sydney"):
            self.assertTrue(W.parse_cities(name)[0], name)


class ParseResponseTest(unittest.TestCase):
    def test_parse_location(self):
        r = W.parse_location(_loc())
        self.assertEqual((r["temp"], r["hi"], r["lo"], r["code"], r["is_day"]), (19.7, 20.3, 16.3, 51, True))
        self.assertEqual((r["desc_en"], r["icon"]), ("Light drizzle", "rain"))
        self.assertEqual(r["asof"], "2026-10-29T14:15-03:00")
        r = W.parse_location(_loc(code=0, is_day=0, off=19800, t="2026-10-29T22:45"))
        self.assertEqual((r["icon"], r["is_day"], r["asof"]), ("moon", False, "2026-10-29T22:45+05:30"))

    def test_parse_location_missing_fields(self):
        r = W.parse_location({"current": {"temperature_2m": None}})
        self.assertEqual((r["temp"], r["hi"], r["lo"], r["icon"], r["asof"], r["is_day"]), (None, None, None, None, None, None))

    def test_fetch_several_places_one_call(self):
        calls = []
        def fake(url, source, timeout=30):
            calls.append((url, source))
            return [_loc(temp=19.7), _loc(temp=18.8, code=0, off=-14400, tz="America/New_York")]
        with mock.patch.object(W, "get_json", side_effect=fake):
            out = W.fetch(["SAO", "NYC"])
        self.assertEqual(len(calls), 1)
        url, source = calls[0]
        self.assertEqual(source, "Open-Meteo")
        self.assertTrue(url.startswith("https://api.open-meteo.com/v1/forecast?"))
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual(q["latitude"], "-23.5505,40.7128")
        self.assertEqual(q["longitude"], "-46.6333,-74.0060")
        self.assertEqual(q["current"], "temperature_2m,weather_code,is_day")
        self.assertEqual(q["daily"], "temperature_2m_max,temperature_2m_min")
        self.assertEqual(q["timezone"], "auto")
        self.assertEqual(out["SAO"]["temp"], 19.7)
        self.assertEqual((out["NYC"]["temp"], out["NYC"]["icon"]), (18.8, "sun"))

    def test_fetch_single_place_is_a_bare_object(self):
        with mock.patch.object(W, "get_json", return_value=_loc(temp=31.0)):
            self.assertEqual(W.fetch(["LON"])["LON"]["temp"], 31.0)

    def test_fetch_rejects_bad_shapes(self):
        for bad in ([_loc()], {"error": True, "reason": "Latitude must be in range"}, "nope", None):
            with mock.patch.object(W, "get_json", return_value=bad):
                with self.assertRaises(SourceError):
                    W.fetch(["SAO", "NYC"])
        with mock.patch.object(W, "get_json", side_effect=ValueError("bad json")):
            with self.assertRaises(SourceError):
                W.fetch(["SAO"])


class CacheTest(unittest.TestCase):
    def setUp(self):
        conn = store.db()
        conn.execute("DELETE FROM kv WHERE k LIKE 'weather:%'")
        conn.commit()

    def _fake(self, calls):
        def fake(url, source, timeout=30):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            n = len(q["latitude"].split(","))
            calls.append(n)
            locs = [_loc(temp=10.0 + i) for i in range(n)]
            return locs if n > 1 else locs[0]
        return fake

    def test_cache_hits_and_batches_only_missing(self):
        calls = []
        with mock.patch.object(W, "get_json", side_effect=self._fake(calls)):
            out, err = W.current(["SAO", "NYC"])
            self.assertIsNone(err)
            self.assertEqual(calls, [2])
            out2, _ = W.current(["SAO", "NYC"])
            self.assertEqual(calls, [2])  # served from cache
            self.assertEqual(out2["NYC"]["temp"], out["NYC"]["temp"])
            self.assertFalse(out2["SAO"]["stale"])
            W.current(["SAO", "NYC", "LON"])
            self.assertEqual(calls, [2, 1])  # only London fetched
            t0 = W.time.time()
            with mock.patch.object(W.time, "time", return_value=t0 + W.TTL + 5):
                W.current(["SAO"])
            self.assertEqual(calls, [2, 1, 1])  # expired after 15 min

    def test_failure_serves_stale_and_leaves_unknown_empty(self):
        calls = []
        with mock.patch.object(W, "get_json", side_effect=self._fake(calls)):
            W.current(["SAO"])
        t0 = W.time.time()
        with mock.patch.object(W, "get_json", side_effect=SourceError("Open-Meteo", "HTTP 503", 503)), \
             mock.patch.object(W.time, "time", return_value=t0 + W.TTL + 5):
            out, err = W.current(["SAO", "NYC"])
        self.assertEqual(err, "Open-Meteo: HTTP 503")
        self.assertTrue(out["SAO"]["stale"])
        self.assertEqual(out["SAO"]["temp"], 10.0)
        self.assertNotIn("NYC", out)

    def test_handler_keeps_clocks_when_weather_fails(self):
        with mock.patch.object(W, "get_json", side_effect=SourceError("Open-Meteo", "network error: timed out")):
            d = W.h_weather({"cities": "NYC,TYO,ATLANTIS"})
        self.assertEqual([r["id"] for r in d["cities"]], ["NYC", "TYO"])
        self.assertEqual(d["unknown"], ["ATLANTIS"])
        self.assertEqual(d["cities"][1]["tz"], "Asia/Tokyo")
        self.assertIsNone(d["cities"][0]["temp"])
        self.assertIn("Open-Meteo", d["error"])
        self.assertEqual(d["attribution"], "Weather data by Open-Meteo.com")
        self.assertEqual(d["license"], "CC BY 4.0")
        json.dumps(d)

    def test_handler_shape(self):
        calls = []
        with mock.patch.object(W, "get_json", side_effect=self._fake(calls)):
            d = W.h_weather({})
        self.assertEqual([r["id"] for r in d["cities"]], W.DEFAULT)
        row = d["cities"][0]
        for k in ("id", "name", "name_en", "region", "tz", "temp", "hi", "lo", "code", "is_day", "desc_pt", "desc_en", "icon", "asof"):
            self.assertIn(k, row)
        self.assertEqual((row["name"], row["region"], row["tz"]), ("São Paulo", "SP, BR", "America/Sao_Paulo"))
        self.assertIsNone(d["error"])
        self.assertFalse(d["stale"])
        self.assertTrue(d["ingested_at"])

    def test_cities_route_never_fetches(self):
        with mock.patch.object(W, "get_json", side_effect=AssertionError("no network here")):
            d = W.h_cities({"cities": "NEW YORK LON FOO"})
        self.assertEqual([c["id"] for c in d["cities"]], ["NYC", "LON"])
        self.assertEqual(d["unknown"], ["FOO"])
        self.assertEqual((d["dropped"], d["max_cities"]), ([], W.MAX_CITIES))
        self.assertNotIn("lat", d["cities"][0])
        self.assertEqual(len(d["catalogue"]), len(W.CITIES))

    def test_routes_report_the_overflow(self):
        toks = " ".join(c[0] for c in W.CITIES[:W.MAX_CITIES + 1])
        with mock.patch.object(W, "get_json", side_effect=AssertionError("no network here")):
            d = W.h_cities({"cities": toks})
        self.assertEqual(len(d["cities"]), W.MAX_CITIES)
        self.assertEqual(d["dropped"], [W.CITIES[W.MAX_CITIES][0]])
        calls = []
        with mock.patch.object(W, "get_json", side_effect=self._fake(calls)):
            d = W.h_weather({"cities": toks})
        self.assertEqual(calls, [W.MAX_CITIES])  # the dropped city is never fetched
        self.assertEqual(d["dropped"], [W.CITIES[W.MAX_CITIES][0]])
        self.assertEqual(d["max_cities"], W.MAX_CITIES)

    def test_routes(self):
        import re
        paths = {"/api/weather": W.h_weather, "/api/weather/cities": W.h_cities}
        for path, fn in paths.items():
            hits = [h for p, h in W.ROUTES_GET if re.match(p, path)]
            self.assertEqual(hits, [fn])


if __name__ == "__main__":
    unittest.main()
