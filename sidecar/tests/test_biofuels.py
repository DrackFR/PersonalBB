"""BIOM: monthly blocks, Brazilian ethanol and the route (biofuels.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from unittest import mock

from personalbb_worker import biofuels as B, config


class Math(unittest.TestCase):
    def test_monthly_block(self):
        obs = {f"{y}-{m:02d}": float(v) for y, v in ((2025, 10), (2026, 12)) for m in range(1, 13)}
        got = B.monthly_block(obs)
        self.assertEqual((got["month"], got["last"], got["sum12"]), ("2026-12", 12.0, 144.0))
        self.assertAlmostEqual(got["y_pct"], 20.0)
        self.assertAlmostEqual(got["sum12_pct"], 20.0)
        short = B.monthly_block({"2026-01": 1.0})
        self.assertIsNone(short["sum12"])
        self.assertIsNone(short["sum12_pct"])
        self.assertIsNone(B.monthly_block({}))

    def test_ethanol_products_and_regions(self):
        got = B.brazil_ethanol({"2026-09": {"ANIDRO": 10.0, "HIDRATADO": 30.0, "R:SUL": 40.0},
                                "2026-10": {"HIDRATADO": 25.0, "R:SUDESTE": 25.0}})
        self.assertEqual(got["total"]["last"], 25.0)
        self.assertEqual(got["anhydrous"]["month"], "2026-09")   # not reported in October: not a zero
        self.assertEqual(got["regions"], [{"name": "SUL", "m3_12m": 40.0}, {"name": "SUDESTE", "m3_12m": 25.0}])

    def test_route_offline(self):
        with mock.patch.object(config, "MODE", "fixtures"), \
                mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used")):
            got = B.h_biom({})
        self.assertEqual(len(got["weekly"]), len(B.WEEKLY))
        self.assertEqual([r["id"] for r in got["us_monthly"]], [u[0] for u in B.US_MONTHLY])
        self.assertTrue(got["br"]["biodiesel"] and got["parity"] and got["fixture"])


if __name__ == "__main__":
    unittest.main()
