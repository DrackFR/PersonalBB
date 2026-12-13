"""STORM: distances, exposure of assets and the route (stormwatch.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, stormwatch as T
from personalbb_worker.sources import geoassets

ASSETS = (("A pt", "A", "oil", 0.0, 0.0), ("B pt", "B", "lng", 0.0, 3.0))


class Math(unittest.TestCase):
    def test_great_circle(self):
        self.assertAlmostEqual(T.distance_km(0, 0, 0, 1), 111.19, places=1)
        self.assertAlmostEqual(T.distance_km(0, 179.5, 0, -179.5), 111.19, places=1)

    def test_radius_depends_on_the_kind(self):
        self.assertEqual([a["name_en"] for a in T.near(0, 0, "hurricane", ASSETS)], ["A", "B"])
        self.assertEqual([a["name_en"] for a in T.near(0, 0.5, "wildfires", ASSETS)], ["A"])
        self.assertEqual(T.near(0, 1.5, "wildfires", ASSETS), [])

    def test_exposed_assets_come_first(self):
        rows = T.exposure([{"title": "fire", "kind": "wildfires", "lat": 0.0, "lon": 3.1}], ASSETS)
        self.assertEqual([(r["name_en"], len(r["events"])) for r in rows], [("B", 1), ("A", 0)])

    def test_route_offline_and_one_source_down(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            got = T.h_storm({})
            self.assertTrue(got["nhc_ok"] and got["storms"] and got["assets"] and got["fixture"])
            with mock.patch.object(T.feeds, "nhc", side_effect=T.feeds.SourceError("NHC", "fora do ar")):
                got = T.h_storm({})
        self.assertFalse(got["nhc_ok"])          # "no storms" and "no answer" are not the same thing
        self.assertEqual(got["errors"], ["NHC: fora do ar"])

    def test_forecast_positions_within_range(self):
        forecast = [{"storm": "X", "points": [{"tau": 0, "lat": 0.0, "lon": 20.0}, {"tau": 48, "lat": 0.0, "lon": 1.0}]}]
        self.assertEqual(T.threats(forecast, 0.0, 0.0), [{"storm": "X", "km": 111, "tau": 48}])
        self.assertEqual(T.threats(forecast, 40.0, 0.0), [])

    def test_sites_without_coordinates_are_left_out_and_totals_add_up(self):
        sites = [{"name": "a", "type": "Gas", "mw": 100, "lat": 0.0, "lon": 0.0}, {"name": "b", "type": "Gas", "mw": 50, "lat": 30.0, "lon": 0.0},
                 {"name": "c", "type": "Gas", "mw": 1, "lat": None, "lon": None}]
        rows = T.locate(sites, [{"title": "fire", "kind": "wildfires", "lat": 0.0, "lon": 0.5}], [])
        got = T.summarise(rows, "mw")
        self.assertEqual((got["sites"], got["exposed"], got["total"], got["exposed_total"]), (2, 1, 150, 100))


class Gcas(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_layers(self):
        power = T.h_gcas({})
        self.assertEqual((power["country"], power["unit"]), ("BRA", "MW"))
        self.assertTrue(all(r["country"] == "BRA" for r in power["rows"]))
        industry = T.h_gcas({"layer": "industry"})
        self.assertEqual((industry["unit"], industry["summary"]["sites"]), ("t CO2e", 3))
        with self.assertRaises(ValueError):
            T.h_gcas({"layer": "x"})

    def test_one_company(self):
        assets = {"name": "Exemplo Energy Corp", "errors": [],
                  "assets": [{"name": "plant", "country": "USA", "sector": "power", "co2e_t": 5.0, "lat": 29.9, "lon": -93.9}]}
        with mock.patch.object(T.co2, "company", return_value=assets):
            got = T.h_gcas_ticker({}, "EXM US")
        self.assertEqual(got["summary"]["sites"], 2)  # the Climate TRACE asset and the GHGRP facility of that name
        self.assertTrue(any(r["events"] or r["forecast"] for r in got["rows"]))


class Forecast(unittest.TestCase):
    def test_points_are_grouped_by_storm_and_ordered(self):
        def f(name, tau, lon):
            return {"properties": {"stormname": name, "tau": tau, "maxwind": 50}, "geometry": {"coordinates": [lon, 10]}}
        got = geoassets.parse_forecast({"features": [f("B", 24, -40), f("A", 12, -50), f("B", 0, -39)]})
        self.assertEqual([(s["storm"], [p["tau"] for p in s["points"]]) for s in got], [("A", [12]), ("B", [0, 24])])
        with self.assertRaises(geoassets.SourceError):
            geoassets.parse_forecast({})

    def test_plants_above_the_floor(self):
        data = (b"country,country_long,name,gppd_idnr,capacity_mw,latitude,longitude,primary_fuel,owner\n"
                b"BRA,Brazil,Big,1,500,-1,-2,Hydro,X\nBRA,Brazil,Small,2,10,-1,-2,Solar,\n")
        self.assertEqual([p["name"] for p in geoassets.parse_plants(data)], ["Big"])


if __name__ == "__main__":
    unittest.main()
