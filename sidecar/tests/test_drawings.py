"""Chart drawings: types accepted by /api/drawings (incl. the arrow tool) and validation."""

from _isolation import TMP as _TMP  # noqa: F401

import unittest

from personalbb_worker import drawings


class DrawingsTest(unittest.TestCase):
    def test_arrow_round_trip(self):
        arrow = {"id": "a1", "type": "arrow", "p": [{"t": 1700000000, "v": 30.5}, {"t": 1700500000, "v": 35.0}], "color": "#3ecf4c"}
        self.assertEqual(drawings.put({"scope": "D", "items": [arrow]}, "petr4")["count"], 1)
        got = drawings.get({"scope": "D"}, "PETR4")["items"]
        self.assertEqual([(d["type"], d["p"], d["color"]) for d in got], [("arrow", arrow["p"], "#3ecf4c")])
        drawings.put({"scope": "D", "items": []}, "PETR4")  # clean up
        self.assertEqual(drawings.get({"scope": "D"}, "PETR4")["items"], [])

    def test_unknown_type_and_bad_points_rejected(self):
        with self.assertRaises(ValueError):
            drawings.put({"items": [{"type": "spiral", "p": [{"t": 1, "v": 1}]}]}, "PETR4")
        with self.assertRaises(ValueError):
            drawings.put({"items": [{"type": "arrow", "p": [{"t": 1, "v": 1}] * 3}]}, "PETR4")


if __name__ == "__main__":
    unittest.main()
