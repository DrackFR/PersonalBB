"""PVMO: the three statistics and the route (solarpv.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import config, net, solarpv as P


class Parsers(unittest.TestCase):
    def test_eia_annual_and_monthly_blocks(self):
        wb = {"t": {1: {1: 2023.0, 2: 33000.0, 3: 1.0, 4: 0.33}, 2: {1: 2024.0}, 3: {1: "January", 2: 2500.0, 3: 1.0, 4: 0.3}}}
        got = P.parse_eia(wb)
        self.assertEqual(got["annual"], [["2023", 0.33, 33.0]])
        self.assertEqual(got["monthly"], [["2024-01", 0.3, 2.5]])

    def test_eia_year_without_an_annual_row_is_summed_from_its_twelve_months(self):
        rows = {1: {1: 2022.0}}
        rows.update({i + 2: {1: m.title(), 2: 100.0, 3: 30.0 if i < 6 else 50.0, 4: 0.3} for i, m in enumerate(P.MONTHS)})
        got = P.parse_eia({"t": rows})
        self.assertEqual((got["annual"], got["derived"]), ([["2022", 0.4, 1.2]], ["2022"]))
        series = next(s for s in P.build(got, [], [], [])["series"] if s["id"] == "eia_a")
        self.assertTrue(series["computed"])

    def test_comex_price_per_kg(self):
        got = P.parse_comex({"data": {"list": [{"year": "2026", "monthNumber": "03", "metricFOB": "2000000", "metricKG": "1000000"}]}})
        self.assertEqual(got, [["2026-03", 2.0, 2.0, 1.0]])
        with self.assertRaises(net.SourceError):
            P.parse_comex({"oops": 1})

    def test_comtrade_world_row_only(self):
        rows = {"data": [{"partnerCode": 0, "motCode": 0, "customsCode": "C00", "partner2Code": 0, "primaryValue": 4e9, "netWgt": 2e9}]}
        self.assertEqual(P.parse_comtrade(rows, 2025), ["2025", 2.0, 4.0, 2000.0])
        self.assertIsNone(P.parse_comtrade({"data": []}, 2025))

    def test_estimated_price_per_watt_is_marked_computed(self):
        got = P.build(None, [["2025-01", 3.0, 1.0, 1.0], ["2026-01", 2.0, 1.0, 1.0]], [], [])
        wp = next(s for s in got["series"] if s["id"] == "br_wp")
        self.assertTrue(wp["computed"])
        self.assertEqual(wp["last"], round(2.0 / P.WATTS_PER_KG, 4))
        self.assertAlmostEqual(wp["y_pct"], -33.333, places=1)


class Route(unittest.TestCase):
    def test_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            got = P.h_pvmo({})
        self.assertTrue(got["fixture"] and got["series"] and got["imports_br"])


if __name__ == "__main__":
    unittest.main()
