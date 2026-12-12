"""STORM: distances, exposure of assets and the route (stormwatch.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, stormwatch as T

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


if __name__ == "__main__":
    unittest.main()
