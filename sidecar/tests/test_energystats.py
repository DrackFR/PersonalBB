"""DOE: the weekly comparisons, refinery runs, the release calendar and the routes (energystats.py)."""
import _isolation  # noqa: F401  (first: pins the state and data dirs to a temp folder)

import socket
import unittest
from datetime import date
from unittest import mock

from personalbb_worker import config, energystats as S


class Math(unittest.TestCase):
    def test_weekly_row_against_the_same_week_of_past_years(self):
        obs = {}
        for year, level, step in ((2024, 100.0, 1.0), (2025, 110.0, 3.0), (2026, 130.0, -5.0)):
            obs[f"{year}-11-27"] = level
            obs[f"{year}-12-04"] = level + step
        row = S.weekly_row(obs)
        self.assertEqual((row["date"], row["last"], row["chg_w"]), ("2026-12-04", 125.0, -5.0))
        self.assertEqual((row["avg5"], row["min5"], row["max5"], row["n5"]), (107.0, 101.0, 113.0, 2))
        self.assertEqual(row["vs_avg"], 18.0)
        self.assertEqual(row["chg_w_avg5"], 2.0)
        self.assertIsNone(S.weekly_row({})["last"])

    def test_a_gap_is_not_a_weekly_change(self):
        self.assertEqual(S.week_change({"2026-01-02": 1.0, "2026-01-09": 4.0, "2026-02-06": 9.0}), {"2026-01-09": 3.0})

    def test_refinery_volume_to_thousand_barrels_a_day(self):
        self.assertAlmostEqual(S.m3_to_kbd(1_000_000, "2026-04"), 1_000_000 * 6.28981 / 30 / 1000)
        rows = S.refinery_rows({"R": {"uf": "SP", "obs": {"2025-10": 100.0, "2026-10": 120.0}}, "E": {"uf": "RJ", "obs": {}}})
        self.assertEqual([r["name"] for r in rows], ["R"])
        self.assertAlmostEqual(rows[0]["y_pct"], 20.0)

    def test_release_days(self):
        rows = {r["tab"] + r["name"][:5]: r for r in S.releases(date(2026, 12, 12))}   # a Saturday
        self.assertEqual(rows["petroleumEIA W"]["date"], "2026-12-16")
        self.assertEqual(rows["gasEIA W"]["date"], "2026-12-17")
        self.assertEqual(rows["rigsBaker"]["date"], "2026-12-18")
        self.assertEqual(rows["opecEIA S"]["date"], "2027-01-09")
        self.assertTrue(all(r["days"] >= 0 for r in rows.values()))


class Routes(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(config, "MODE", "fixtures"),
                  mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network used"))):
            p.start()
            self.addCleanup(p.stop)

    def test_every_route_answers(self):
        pet = S.h_petroleum({})
        self.assertEqual({r["id"] for r in pet["rows"]}, {w[0] for w in S.WPSR})
        self.assertTrue(pet["week"] and pet["fixture"])
        self.assertEqual(S.h_series({"id": "WCESTUS1"})["unit"], "mil bbl")
        self.assertEqual(len(S.h_series({"id": "nw2_epg0_swo_r48_bcf"})["rows"]), 104)
        gas = S.h_gas({})
        self.assertEqual(len(gas["rows"]), len(S.REGIONS))
        self.assertEqual({b["id"] for b in gas["balance"]}, {g[0] for g in S.GAS_TOTALS})
        self.assertEqual({r["id"] for r in S.h_rigs({})["rows"]}, {"total", "oil", "gas", "onshore", "offshore"})
        ref = S.h_refining({})
        self.assertTrue(ref["us"]["weekly"] and ref["br"]["refineries"])
        self.assertEqual(len(S.h_calendar({})["rows"]), 6)

    def test_unknown_series(self):
        with self.assertRaises(ValueError):
            S.h_series({"id": "XYZ"})


if __name__ == "__main__":
    unittest.main()
