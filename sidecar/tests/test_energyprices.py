"""NRGP: cracks, spreads, pump parity and the routes in fixtures mode (energyprices.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, energyprices as P, fixtures


class Math(unittest.TestCase):
    def test_crack_formulas_in_dollars_per_barrel(self):
        spot = {"GAS_GC": {"d": 2.0}, "ULSD_GC": {"d": 2.5}, "WTI": {"d": 70.0}}
        got = {c["id"]: c["obs"]["d"] for c in P.cracks(spot)}
        self.assertAlmostEqual(got["321_GC"], (2 * 84 + 105 - 210) / 3)
        self.assertAlmostEqual(got["211_GC"], (84 + 105 - 140) / 2)
        self.assertAlmostEqual(got["GAS_GC"], 14.0)
        self.assertNotIn("321_NY", got)   # a leg is missing: no series, never a zero

    def test_spreads_convert_ttf_to_dollars_per_mmbtu(self):
        fut = {"TTF=F": {"d": 34.12141633}, "EURUSD=X": {"d": 1.1}, "NG=F": {"d": 3.0}, "JKM=F": {"d": 12.0}}
        got = {s["id"]: s["obs"]["d"] for s in P.spreads({"BRENT": {"d": 84.0}, "WTI": {"d": 80.0}}, fut)}
        self.assertAlmostEqual(got["TTF_HH"], 11.0 - 3.0)
        self.assertAlmostEqual(got["JKM_TTF"], 1.0)
        self.assertEqual(got["BRENT_WTI"], 4.0)
        self.assertNotIn("GAS_NY_GC", got)
        self.assertEqual([s["id"] for s in P.spreads({"BRENT": {"d": 1.0}}, {})], [])

    def test_parity_by_state(self):
        cells = {"ETANOL": {"w": {"SP": [8.0, 2], "BR": [4.5, 1], "AC": [0.0, 0]}}, "GASOLINA": {"w": {"SP": [6.0, 1], "BR": [6.0, 1], "AC": [1.0, 1]}}}
        got = {r["uf"]: r["ratio"] for r in P.parity(cells, "w")}
        self.assertAlmostEqual(got["SP"], 4 / 6 * 100)
        self.assertNotIn("AC", got)


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_every_route_answers_with_provenance(self):
        for handler in (P.h_spot, P.h_history, P.h_cracks, P.h_spreads, P.h_global, P.h_brazil):
            got = handler({})
            self.assertTrue(got["fixture"], handler.__name__)
            self.assertEqual(got["source"], fixtures.SOURCE)
        self.assertEqual({r["id"] for r in P.h_spot({})["rows"]}, {s[0] for s in P.SPOT})
        self.assertEqual(len(P.h_cracks({})["rows"]), len(P.CRACKS))
        self.assertTrue(P.h_brazil({})["rows"])
        self.assertTrue(P.h_global({})["rows"][0]["points"])

    def test_history_parameters(self):
        got = P.h_history({"ids": "brent", "from": "2025-01-01"})
        self.assertEqual([s["id"] for s in got["series"]], ["BRENT"])
        self.assertGreaterEqual(got["series"][0]["points"][0][0], "2025-01-01")
        with self.assertRaises(ValueError):
            P.h_history({"ids": "NOPE"})
        with self.assertRaises(ValueError):
            P.h_history({"from": "ontem"})


if __name__ == "__main__":
    unittest.main()
