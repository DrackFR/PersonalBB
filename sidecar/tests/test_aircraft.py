"""AIR: adsb.lol / OpenSky normalization, budget pacing, cache, watchlist and trails (no network)."""

from _isolation import TMP as _TMP  # noqa: F401

import time
import unittest
from unittest import mock

from personalbb_worker import aircraft, store
from personalbb_worker.net import SourceError
from personalbb_worker.sources import adsblol, opensky

NOW_MS = 1793205600000
# Shaped like https://api.adsb.lol/v2/point/... responses.
AC_AIR = {"hex": "e49fc2", "type": "adsb_icao", "flight": "TAM3695 ", "r": "PS-LHC", "t": "A20N", "alt_baro": 26525,
          "alt_geom": 28175, "gs": 502.7, "track": 117.48, "baro_rate": -832, "squawk": "3445", "emergency": "none",
          "category": "A3", "lat": -23.5, "lon": -46.6, "seen_pos": 1.5, "seen": 0.2, "messages": 22623, "rssi": -26.1}
AC_GROUND = {"hex": "e49f06", "type": "adsb_icao", "flight": "PSBBD", "alt_baro": "ground", "gs": 0.1, "track": 59.06,
             "lat": -23.63, "lon": -46.65, "seen_pos": 3.0, "seen": 1.0, "category": "A7"}
AC_NOPOS = {"hex": "~2d0f11", "type": "tisb_other", "alt_baro": 3000, "seen": 4.0}
AC_FAR = {"hex": "ab9dc3", "type": "mlat", "flight": "N848C", "alt_baro": 12300, "gs": 365.7, "lat": -22.0, "lon": -47.8,
          "seen_pos": 0.1, "seen": 0.0}
HDRS = {"x-ratelimit-limit": "4, 4;w=1, 60;w=60, 500;w=86400", "x-ratelimit-remaining": "3", "x-ratelimit-reset": "1"}
# OpenSky /states/all state vector with extended=1 (18 fields).
SV = ["e49ec9", "AZU5041 ", "Brazil", 1793205590, 1793205598, -47.3561, -22.8484, 1767.84, False, 133.14, 126.52, -0.65,
      None, 1874.52, "1234", False, 0, 4]


def payload(*acs):
    return {"ac": [dict(a) for a in acs], "msg": "No error", "now": NOW_MS, "total": len(acs)}


def reset():
    aircraft._cache.clear()
    aircraft._last_ts.clear()
    aircraft._watch_cache["idx"] = None
    conn = aircraft._db()
    conn.execute("DELETE FROM air_watch")
    conn.execute("DELETE FROM air_track")
    conn.execute("DELETE FROM kv WHERE k LIKE 'air:budget:%'")
    conn.commit()


class NormalizeTest(unittest.TestCase):
    def test_adsblol_units_ground_and_missing_position(self):
        now = NOW_MS / 1000
        a = adsblol.normalize(AC_AIR, now)
        self.assertEqual((a["icao24"], a["callsign"], a["registration"], a["type"]), ("e49fc2", "TAM3695", "PS-LHC", "A20N"))
        self.assertEqual(a["alt_baro_m"], round(26525 * 0.3048))
        self.assertEqual(a["alt_geom_m"], round(28175 * 0.3048))       # barometric and geometric kept apart
        self.assertAlmostEqual(a["gs_ms"], 258.6, places=1)             # knots -> m/s
        self.assertAlmostEqual(a["vrate_ms"], -4.23, places=2)          # ft/min -> m/s
        self.assertIsNone(a["emergency"])                               # "none" is not an emergency
        self.assertEqual((a["pos_age_s"], a["position_source"]), (1.5, "ADS-B"))
        self.assertEqual(a["pos_time"], round(now - 1.5, 1))
        g = adsblol.normalize(AC_GROUND, now)
        self.assertTrue(g["on_ground"])
        self.assertIsNone(g["alt_baro_m"])                              # literal "ground" is not parsed as a number
        n = adsblol.normalize(AC_NOPOS, now)
        self.assertEqual((n["icao24"], n["id_kind"]), ("2d0f11", "non-icao"))
        self.assertIsNone(n["lat"])                                     # no position -> never 0,0
        self.assertIsNone(n["pos_age_s"])

    def test_adsblol_limits_and_radius(self):
        self.assertEqual(adsblol.parse_limits(HDRS), {"daily": 500, "per_minute": 60, "remaining": 3})
        lat, lon, r, trunc = adsblol.radius_for_bbox(-24.0, -47.25, -23.0, -46.0)
        self.assertEqual((lat, lon, trunc), (-23.5, -46.625, False))
        self.assertTrue(40 < r < 50)
        self.assertEqual(adsblol.radius_for_bbox(-30, -55, -10, -35)[2:], (250, True))

    def test_opensky_state_vector(self):
        r = opensky.normalize(SV, 1793205600)
        self.assertEqual((r["icao24"], r["callsign"], r["origin_country"], r["category"]), ("e49ec9", "AZU5041", "Brazil", "A3"))
        self.assertEqual((r["lat"], r["lon"], r["alt_baro_m"], r["gs_ms"]), (-22.8484, -47.3561, 1768, 133.1))
        self.assertEqual((r["pos_age_s"], r["contact_age_s"], r["position_source"]), (10, 2, "ADS-B"))
        self.assertEqual([opensky.credit_cost(0, 0, a, 1) for a in (25, 26, 400, 401)], [1, 2, 3, 4])

    def test_country_block(self):
        self.assertEqual(aircraft.country_of("e49fc2"), "Brazil")
        self.assertEqual(aircraft.country_of("a1b2c3"), "United States")
        self.assertIsNone(aircraft.country_of("zzzzzz"))


class RegionTest(unittest.TestCase):
    def setUp(self):
        reset()

    def test_cache_pacing_and_shared_snapshot(self):
        with mock.patch.object(adsblol, "request_json", return_value=(payload(AC_AIR, AC_GROUND, AC_NOPOS, AC_FAR), HDRS)) as g:
            r = aircraft.region({"bbox": "-24,-47.25,-23,-46"})
            self.assertEqual(g.call_count, 1)
            self.assertIn("/v2/point/-23.5000/-46.6250/", g.call_args[0][0])
            self.assertEqual(r["count"], 2)                      # AC_FAR is inside the circle but outside the box
            self.assertEqual(r["no_position"], 1)
            self.assertEqual(r["aircraft"][0]["origin_country"], "Brazil")
            self.assertEqual((r["budget"]["used"], r["budget"]["limit"]), (1, 500))
            again = aircraft.region({"bbox": "-23.9,-47.1,-23.1,-46.1"})  # same snapped box, inside the floor
            self.assertEqual(g.call_count, 1)
            self.assertEqual(again["count"], 2)
            other = aircraft.region({"bbox": "-23.2,-43.6,-22.6,-42.9"})  # another region before the pacing interval
            self.assertEqual(g.call_count, 1)
            self.assertTrue(other["paced"] and other["pending"])
            self.assertEqual(other["aircraft"], [])
            self.assertGreaterEqual(other["next_in"], 15)

    def test_paced_and_429_serve_the_last_snapshot(self):
        with mock.patch.object(adsblol, "request_json", return_value=(payload(AC_AIR), HDRS)):
            aircraft.region({})
        key = next(iter(aircraft._cache))
        aircraft._cache[key]["epoch"] -= 60                       # older than the floor
        st = aircraft._bstate("adsblol")
        st["last_call"] = 0
        aircraft._bsave("adsblol", st)
        err = SourceError("adsb.lol", "HTTP 429", 429)
        err.retry_after = 120
        with mock.patch.object(adsblol, "request_json", side_effect=err):
            r = aircraft.region({})
        self.assertEqual((r["count"], r["paced"], r["error"]), (1, True, "adsb.lol: HTTP 429"))
        self.assertIsNotNone(r["budget"]["blocked_until"])
        self.assertGreaterEqual(r["next_in"], 100)
        with mock.patch.object(adsblol, "request_json") as g:    # blocked: no upstream call at all
            aircraft.region({})
            g.assert_not_called()

    def test_interval_spreads_the_daily_budget(self):
        st = {"day": aircraft._utc_day(), "used": 0, "poller_used": 0, "limit": 500, "remaining_hdr": None}
        midnight = 1793145600  # 2026-10-28T00:00:00Z
        noon = midnight + 13 * 3600  # more than 3 h left in the UTC day
        self.assertAlmostEqual(aircraft._interval("adsblol", st, 1, noon), 10800 / 500, places=3)
        st["used"] = 499
        self.assertGreater(aircraft._interval("adsblol", st, 1, noon), 3600)  # nothing left: wait for the new day
        st["used"] = 0
        late = midnight + 86400 - 600  # ten minutes before midnight UTC
        self.assertEqual(aircraft._interval("adsblol", st, 1, late), 15)  # the provider floor

    def test_opensky_needs_recorded_permission(self):
        with mock.patch.object(opensky.secrets, "get", return_value=""):
            r = aircraft.region({"src": "opensky"})
            self.assertTrue(r["permission_required"])
            with self.assertRaises(SourceError):
                opensky.states(-24, -47, -23, -46)
        perm = {"OPENSKY_PERMISSION": "e-mail OpenSky 2026-10-28"}
        hdrs = {"x-rate-limit-remaining": "395"}
        with mock.patch.object(opensky.secrets, "get", side_effect=lambda n: perm.get(n, "")), \
                mock.patch.object(opensky, "request_json", return_value=({"time": 1793205600, "states": [SV]}, hdrs)) as g:
            r = aircraft.region({"src": "opensky", "bbox": "-23,-47.5,-22.5,-47"})
            self.assertIn("lamin=-23.0000&lomin=-47.5000&lamax=-22.5000&lomax=-47.0000", g.call_args[0][0])
            self.assertIsNone(g.call_args[1].get("headers"))     # anonymous: no Authorization header
            self.assertEqual((r["count"], r["auth"], r["budget"]["remaining"]), (1, "anonymous", 395))

    def test_bbox_validation(self):
        for bad in ("1,2,3", "-23,-46,-24,-47", "-60,-80,0,-20"):
            with self.assertRaises(ValueError):
                aircraft.region({"bbox": bad})
        with self.assertRaises(ValueError):
            aircraft.region({"src": "flightradar"})


class WatchTrailTest(unittest.TestCase):
    def setUp(self):
        reset()

    def test_classify(self):
        self.assertEqual(aircraft.classify("E49EC9"), ("e49ec9", "icao24"))
        self.assertEqual(aircraft.classify(" tam 3695 "), ("TAM3695", "callsign"))
        self.assertEqual(aircraft.classify("CS:ABC123"), ("ABC123", "callsign"))
        self.assertEqual(aircraft.classify("abc123", "callsign"), ("ABC123", "callsign"))
        for bad, kind in (("E49EC", "icao24"), ("TOO-LONG-CALL", None), ("", None)):
            with self.assertRaises(ValueError):
                aircraft.classify(bad, kind)

    def test_only_watched_aircraft_are_recorded_with_gaps(self):
        aircraft.watch_edit({"ident": "e49fc2"})
        aircraft.watch_edit({"ident": "PSBBD", "kind": "callsign"})
        t0 = time.time() - 3600

        def rec(icao, cs, t, lon=-46.6):
            return {"icao24": icao, "callsign": cs, "lat": -23.5, "lon": lon, "pos_time": t, "alt_baro_m": 1000,
                    "gs_ms": 100.0, "track": 90.0, "on_ground": False}
        batch = [rec("e49fc2", "TAM3695", t0), rec("e49fc2", "TAM3695", t0 + 5),   # second point too close: skipped
                 rec("e49fc2", "TAM3695", t0 + 30), rec("e49fc2", "TAM3695", t0 + 2000),  # > 10 min gap
                 rec("e49f06", "PSBBD", t0 + 10), rec("e48cc2", "PRJNW", t0)]           # last one not watched
        self.assertEqual(aircraft._record(batch, "adsb.lol"), 4)
        tr = aircraft.trail({}, "E49FC2")
        self.assertEqual(len(tr["points"]), 3)
        self.assertEqual([len(s) for s in tr["segments"]], [2, 1])
        self.assertTrue(tr["watched"])
        items = {i["ident"]: i for i in aircraft.watch_list()["items"]}
        self.assertEqual((items["e49fc2"]["points"], items["PSBBD"]["points"]), (3, 1))
        self.assertEqual(aircraft.trail({}, "e48cc2")["points"], [])
        aircraft.watch_edit({"ident": "e49fc2", "remove": True})   # its trail goes with it; the other stays
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM air_track")["n"], 1)
        aircraft.watch_edit({"ident": "PSBBD", "kind": "callsign", "remove": True})
        self.assertEqual(store.one("SELECT COUNT(*) AS n FROM air_track")["n"], 0)

    def test_poller_batches_and_uses_its_own_share(self):
        self.assertEqual(aircraft.poll_watch_once(), {"skipped": "lista vazia"})
        aircraft.watch_edit({"ident": "e49fc2"})
        aircraft.watch_edit({"ident": "e49f06"})
        aircraft.watch_edit({"ident": "N848C", "kind": "callsign"})
        calls = []

        def fake(url, source, **kw):
            calls.append(url)
            return payload(AC_AIR, AC_GROUND) if "/hex/" in url else payload(AC_FAR), HDRS
        with mock.patch.object(adsblol, "request_json", side_effect=fake):
            r = aircraft.poll_watch_once()
        self.assertEqual(r, {"seen": 3, "recorded": 3, "requests": 2})
        self.assertEqual(sorted(u.split("/v2/")[1] for u in calls), ["callsign/N848C", "hex/e49f06,e49fc2"])
        st = aircraft._bstate("adsblol")
        self.assertEqual((st["used"], st["poller_used"]), (2, 2))
        self.assertEqual(aircraft._reserve("adsblol", st), 148)      # 30 % of 500, minus what the poller used
        self.assertEqual(aircraft._poller_interval(2), 86400 * 2 / 150)
        st["poller_used"] = 150
        aircraft._bsave("adsblol", st)
        self.assertEqual(aircraft.poll_watch_once(), {"skipped": "cota diária do monitor esgotada"})


if __name__ == "__main__":
    unittest.main()
