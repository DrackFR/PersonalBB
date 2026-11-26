"""Chart drawings: types accepted by /api/drawings (incl. the arrow tool) and validation."""

from _isolation import TMP as _TMP  # noqa: F401

import re
import unittest
from pathlib import Path

from personalbb_worker import drawings


class DrawingsTest(unittest.TestCase):
    def test_arrow_round_trip(self):
        arrow = {"id": "a1", "type": "arrow", "p": [{"t": 1700000000, "v": 30.5}, {"t": 1700500000, "v": 35.0}], "color": "#3ecf4c"}
        self.assertEqual(drawings.put({"scope": "D", "items": [arrow]}, "petr4")["count"], 1)
        got = drawings.get({"scope": "D"}, "PETR4")["items"]
        self.assertEqual([(d["type"], d["p"], d["color"]) for d in got], [("arrow", arrow["p"], "#3ecf4c")])
        drawings.put({"scope": "D", "items": []}, "PETR4")  # clean up
        self.assertEqual(drawings.get({"scope": "D"}, "PETR4")["items"], [])

    def test_every_tool_of_the_drawing_bar_is_accepted(self):
        # the list of the bar itself: a tool the worker does not know makes the whole set of a security fail to save
        ui = (Path(__file__).resolve().parents[2] / "apps/desktop/src/functions/drawings.ts").read_text("utf-8")
        decl = re.search(r"type Tool = ([^;]+);", ui).group(1)
        tools = {x for x in re.findall(r'"(\w+)"', decl)} - {"select", "alert"}
        self.assertIn("ray", tools)
        self.assertEqual(tools - set(drawings.TYPES), set())
        items = [{"id": t, "type": t, "p": [{"t": 1700000000 + i, "v": 30.0 + i} for i in range(drawings.TYPES[t])], "w": 2, "dash": 1, "sd": 1.5, "ext": True}
                 for t in sorted(tools)]
        self.assertEqual(drawings.put({"scope": "D", "items": items}, "IDX_N225.YF")["count"], len(items))
        got = drawings.get({"scope": "D"}, "idx_n225.yf")["items"]
        self.assertEqual([(d["type"], len(d["p"]), d["w"], d["dash"], d["sd"], d["ext"]) for d in got],
                         [(t, drawings.TYPES[t], 2, 1, 1.5, True) for t in sorted(tools)])
        drawings.put({"scope": "D", "items": []}, "IDX_N225.YF")

    def test_ids_with_underscore_and_series_ids_are_routed(self):
        for pat, _ in (*drawings.ROUTES_GET, *drawings.ROUTES_POST):
            for sec in ("IDX_N225.YF", "EURUSD_X.YF", "SGS:432", "SGS%3A432", "^GSPC", "PETR4"):
                self.assertTrue(re.match(pat, f"/api/drawings/{sec}"), sec)

    def test_scopes_by_field_and_currency(self):
        line = {"id": "h", "type": "hline", "p": [{"t": 1700000000, "v": 12.0}]}
        drawings.put({"scope": "D:PE_RATIO", "items": [line]}, "PETR4")
        self.assertEqual(drawings.get({"scope": "D"}, "PETR4")["items"], [])
        self.assertEqual(len(drawings.get({"scope": "D:PE_RATIO"}, "PETR4")["items"]), 1)
        drawings.put({"scope": "D:PE_RATIO", "items": []}, "PETR4")
        with self.assertRaises(ValueError):
            drawings.get({"scope": "X"}, "PETR4")
        with self.assertRaises(ValueError):
            drawings.get({"scope": "D:../x"}, "PETR4")

    def test_out_of_range_style_is_dropped_not_stored(self):
        d = {"id": "t", "type": "trend", "p": [{"t": 1, "v": 1}, {"t": 2, "v": 2}], "w": 99, "dash": "x", "fill": "yes"}
        drawings.put({"items": [d]}, "PETR4")
        got = drawings.get({}, "PETR4")["items"][0]
        self.assertEqual({k for k in got} & {"w", "dash", "fill"}, set())
        drawings.put({"items": []}, "PETR4")

    def test_unknown_type_and_bad_points_rejected(self):
        with self.assertRaises(ValueError):
            drawings.put({"items": [{"type": "spiral", "p": [{"t": 1, "v": 1}]}]}, "PETR4")
        with self.assertRaises(ValueError):
            drawings.put({"items": [{"type": "arrow", "p": [{"t": 1, "v": 1}] * 3}]}, "PETR4")


if __name__ == "__main__":
    unittest.main()
